from django.db import transaction
from django.utils import timezone

from .models import (
    Alert,
    ChecklistTemplate,
    CorrectiveAction,
    Equipment,
    Inspection,
    InspectionPhoto,
    InspectionResult,
)


def active_equipment():
    return Equipment.objects.active().filter(site__archived_at__isnull=True)


def toggle_archive(obj):
    obj.archived_at = None if obj.archived_at else timezone.now()
    obj.save(update_fields=["archived_at"])
    return obj.archived_at is not None


def move_checklist_item(item, direction):
    siblings = list(item.template.items.active().order_by("order", "id"))
    index = next((position for position, sibling in enumerate(siblings) if sibling.pk == item.pk), None)
    if index is None:
        return
    swap_with = index - 1 if direction == "up" else index + 1
    if swap_with < 0 or swap_with >= len(siblings):
        return
    siblings[index], siblings[swap_with] = siblings[swap_with], siblings[index]
    for position, sibling in enumerate(siblings, start=1):
        if sibling.order != position:
            sibling.order = position
            sibling.save(update_fields=["order"])


def default_template():
    template = ChecklistTemplate.objects.order_by("id").first()
    if template is None:
        template = ChecklistTemplate.objects.create(
            name="Standard equipment check",
            description="Used for every machine on a round.",
        )
    return template


@transaction.atomic
def record_inspection(*, equipment, inspector, template, item_payload, notes, photos=None):
    critical_fails = []
    other_fails = []
    for entry in item_payload:
        if entry["result"] == InspectionResult.RESULT_FAIL:
            if entry["item"].is_critical:
                critical_fails.append(entry["item"])
            else:
                other_fails.append(entry["item"])

    if critical_fails:
        overall = Inspection.RESULT_FAIL
        inspected_status = Equipment.STATUS_CRITICAL
        severity = Alert.SEVERITY_CRITICAL
        failed_items = critical_fails
    elif other_fails:
        overall = Inspection.RESULT_FAIL
        inspected_status = Equipment.STATUS_WARNING
        severity = Alert.SEVERITY_WARNING
        failed_items = other_fails
    else:
        overall = Inspection.RESULT_PASS
        inspected_status = Equipment.STATUS_OPERATIONAL
        severity = None
        failed_items = []

    # Offline is a manual hold. A round records the result and any alert,
    # but it does not take the machine out of that hold or downgrade it.
    held_offline = equipment.status == Equipment.STATUS_OFFLINE
    new_status = Equipment.STATUS_OFFLINE if held_offline else inspected_status

    inspection = Inspection.objects.create(
        equipment=equipment,
        inspector=inspector,
        template=template,
        overall_result=overall,
        notes=notes,
    )
    InspectionResult.objects.bulk_create(
        [
            InspectionResult(
                inspection=inspection,
                item=entry["item"],
                result=entry["result"],
                note=entry["note"],
            )
            for entry in item_payload
        ]
    )
    for photo in photos or []:
        InspectionPhoto.objects.create(inspection=inspection, image=photo)

    equipment.status = new_status
    equipment.last_inspected_at = inspection.submitted_at
    equipment.save(update_fields=["status", "last_inspected_at"])

    if severity:
        names = ", ".join(item.text for item in failed_items[:3])
        Alert.objects.create(
            equipment=equipment,
            inspection=inspection,
            severity=severity,
            message=f"{equipment.name}: {names}",
        )
    if overall == Inspection.RESULT_PASS:
        resolve_open_alerts(equipment, inspection)
    return inspection


def resolve_open_alerts(equipment, inspection):
    open_ids = list(
        Alert.objects.unresolved().filter(equipment=equipment).values_list("pk", flat=True)
    )
    if not open_ids:
        return
    Alert.objects.filter(pk__in=open_ids).update(
        resolved_at=inspection.submitted_at,
        resolved_by_id=inspection.inspector_id,
        resolved_inspection_id=inspection.pk,
    )
    CorrectiveAction.objects.filter(alert_id__in=open_ids, closed_at__isnull=True).update(
        closed_at=inspection.submitted_at,
        closed_by_id=inspection.inspector_id,
    )


def assign_corrective_action(*, alert, assignee, due_on):
    action, _created = CorrectiveAction.objects.update_or_create(
        alert=alert,
        defaults={"assignee": assignee, "due_on": due_on},
    )
    return action


def close_corrective_action(*, alert, user, fix_note, photo):
    action = alert.action
    action.fix_note = fix_note
    action.photo = photo
    action.closed_at = timezone.now()
    action.closed_by = user
    action.save()
    alert.resolved_at = action.closed_at
    alert.resolved_by = user
    alert.save(update_fields=["resolved_at", "resolved_by"])
    return action


def status_from_latest_inspection(equipment):
    latest = equipment.inspections.order_by("-submitted_at", "-id").first()
    if latest is None or latest.overall_result == Inspection.RESULT_PASS:
        return Equipment.STATUS_OPERATIONAL
    critical_fail = latest.results.filter(
        result=InspectionResult.RESULT_FAIL,
        item__is_critical=True,
    ).exists()
    if critical_fail:
        return Equipment.STATUS_CRITICAL
    return Equipment.STATUS_WARNING
