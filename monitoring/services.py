from django.db import transaction

from .models import Alert, ChecklistTemplate, Equipment, Inspection, InspectionPhoto, InspectionResult


def default_template():
    template = ChecklistTemplate.objects.order_by("id").first()
    if template is None:
        template = ChecklistTemplate.objects.create(
            name="Standard equipment check",
            description="Used for every machine on a round.",
        )
    return template


@transaction.atomic
def record_inspection(*, equipment, inspector, template, item_payload, notes, photo):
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
        new_status = Equipment.STATUS_CRITICAL
        severity = Alert.SEVERITY_CRITICAL
        failed_items = critical_fails
    elif other_fails:
        overall = Inspection.RESULT_FAIL
        new_status = Equipment.STATUS_WARNING
        severity = Alert.SEVERITY_WARNING
        failed_items = other_fails
    else:
        overall = Inspection.RESULT_PASS
        new_status = Equipment.STATUS_OPERATIONAL
        severity = None
        failed_items = []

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
    if photo:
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
    return inspection
