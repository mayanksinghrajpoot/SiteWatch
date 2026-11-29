import logging
from datetime import datetime, time, timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from .notifications import notify_critical_alert
from .queries import bump_alert_counts, run_together
from .models import (
    Alert,
    ChecklistTemplate,
    CorrectiveAction,
    Equipment,
    Inspection,
    InspectionPhoto,
    InspectionResult,
)


logger = logging.getLogger(__name__)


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


FREQUENCY_DAYS = {
    Equipment.FREQUENCY_DAILY: 1,
    Equipment.FREQUENCY_WEEKLY: 7,
    Equipment.FREQUENCY_MONTHLY: 30,
}


def schedule_state(equipment, today=None):
    """due, overdue, or scheduled. A missing round is overdue even if status is operational."""
    today = today or timezone.localdate()
    interval = FREQUENCY_DAYS.get(equipment.frequency, 7)
    if equipment.last_inspected_at is None:
        return "overdue"
    last = timezone.localtime(equipment.last_inspected_at).date()
    due_on = last + timedelta(days=interval)
    if due_on < today:
        return "overdue"
    if due_on == today:
        return "due"
    return "scheduled"


def schedule_rows(site_ids, today=None, machines=None):
    due = []
    overdue = []
    if machines is None:
        machines = active_equipment().filter(site_id__in=site_ids).select_related("site")
    for machine in machines:
        state = schedule_state(machine, today)
        if state == "scheduled":
            continue
        row = {
            "id": machine.id,
            "name": machine.name,
            "code": machine.code,
            "site": machine.site.name,
            "frequency": machine.get_frequency_display(),
            "href": f"/equipment/{machine.pk}/",
        }
        (due if state == "due" else overdue).append(row)
    return due, overdue


def trend_report(site_ids):
    today = timezone.localdate()
    start = today - timedelta(days=13)
    start_at = timezone.make_aware(datetime.combine(start, time.min))

    def day_counts():
        return list(
            Inspection.objects.filter(equipment__site_id__in=site_ids, submitted_at__gte=start_at)
            .annotate(day=TruncDate("submitted_at"))
            .values("day")
            .annotate(total=Count("id"))
        )

    def machine_rows():
        return list(
            Equipment.objects.filter(site_id__in=site_ids, archived_at__isnull=True, site__archived_at__isnull=True)
            .annotate(
                rounds=Count("inspections", filter=Q(inspections__submitted_at__gte=start_at)),
                fails=Count(
                    "inspections",
                    filter=Q(
                        inspections__submitted_at__gte=start_at,
                        inspections__overall_result=Inspection.RESULT_FAIL,
                    ),
                ),
            )
            .filter(rounds__gt=0)
            .order_by("-fails", "code")
        )

    def acknowledged():
        return list(
            Alert.objects.filter(
                equipment__site_id__in=site_ids,
                acknowledged_at__isnull=False,
                created_at__gte=start_at,
            ).only("created_at", "acknowledged_at")
        )

    counted_rows, machines, samples = run_together([day_counts, machine_rows, acknowledged])
    counted = {row["day"]: row["total"] for row in counted_rows}
    days = []
    for offset in range(14):
        day = start + timedelta(days=offset)
        days.append({"day": day, "total": counted.get(day, 0)})
    peak = max((row["total"] for row in days), default=0)
    for row in days:
        row["label"] = row["day"].strftime("%b ") + str(row["day"].day)
        row["width"] = 0 if peak == 0 else round(row["total"] * 100 / peak)
    fail_rates = [
        {
            "code": machine.code,
            "name": machine.name,
            "rounds": machine.rounds,
            "fails": machine.fails,
            "rate": round(machine.fails * 100 / machine.rounds),
        }
        for machine in machines
    ]
    samples = [
        (alert.acknowledged_at - alert.created_at).total_seconds()
        for alert in samples
    ]
    acknowledge_hours = round(sum(samples) / len(samples) / 3600, 1) if samples else None
    return {
        "days": days,
        "fail_rates": fail_rates,
        "acknowledge_hours": acknowledge_hours,
        "acknowledge_count": len(samples),
    }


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

    alert = None
    if severity:
        names = ", ".join(item.text for item in failed_items[:3])
        alert = Alert.objects.create(
            equipment=equipment,
            inspection=inspection,
            severity=severity,
            message=f"{equipment.name}: {names}",
        )
    if overall == Inspection.RESULT_PASS:
        resolve_open_alerts(equipment, inspection)
    if alert is not None and alert.severity == Alert.SEVERITY_CRITICAL:
        notify_critical_alert(alert)
    logger.info(
        "event=inspection_recorded equipment=%s result=%s status=%s",
        equipment.code,
        overall,
        new_status,
    )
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
    bump_alert_counts()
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
