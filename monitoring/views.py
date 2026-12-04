import csv
import io
import json
from datetime import datetime, time, timedelta
from math import ceil
from pathlib import Path

import qrcode
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Page, Paginator
from django.db.models import Count, Q, Window
from django.forms import ImageField
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.formats import date_format
from django.views.decorators.http import require_POST
from django.views.static import serve

from .accounts import invite_user, send_password_link
from .forms import (
    AssignActionForm,
    ChecklistItemForm,
    ChecklistTemplateForm,
    EquipmentForm,
    InviteForm,
    SiteAccessForm,
    SiteForm,
)
from .models import (
    Alert,
    ChecklistItem,
    ChecklistTemplate,
    CorrectiveAction,
    Equipment,
    Inspection,
    InspectionPhoto,
    InspectionResult,
    Profile,
    PushSubscription,
    Site,
)
from .queries import open_alert_count, run_together
from .roles import assigned_site_ids, get_role, require_roles
from .services import (
    active_equipment,
    default_template,
    assign_corrective_action,
    close_corrective_action,
    move_checklist_item,
    record_inspection,
    schedule_rows,
    schedule_state,
    status_from_latest_inspection,
    trend_report,
    toggle_archive,
)

PAGE_SIZE = 10


def _page_number(request):
    raw = request.GET.get("page") or "1"
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 1


def paired_page(request, build_qs):
    """One query returns this page and the full count, unless the page is out of range."""
    requested = _page_number(request)
    guess = requested if requested >= 1 else 1
    start = (guess - 1) * PAGE_SIZE
    rows = list(build_qs().annotate(_page_total=Window(expression=Count("pk")))[start : start + PAGE_SIZE])
    total = rows[0]._page_total if rows else 0
    if not rows and requested > 1:
        total = build_qs().count()
    last = max(1, ceil(total / PAGE_SIZE)) if total else 1
    number = requested if 1 <= requested <= last else last
    if number != guess:
        start = (number - 1) * PAGE_SIZE
        rows = list(build_qs()[start : start + PAGE_SIZE])
    paginator = Paginator(rows, PAGE_SIZE)
    paginator.count = total
    return Page(rows, number, paginator)


def _with_nav_count(user, func):
    get_role(user)
    value, total = run_together([func, lambda: open_alert_count(user)])
    user._open_alert_count = total
    return value


def _choices(rows, label, blank=False):
    choices = [(row.pk, label(row)) for row in rows]
    if blank:
        return [("", "---------"), *choices]
    return choices


def _set_choices(form, **named):
    for name, choices in named.items():
        form.fields[name].choices = choices


RESULT_VALUES = {
    InspectionResult.RESULT_PASS,
    InspectionResult.RESULT_FAIL,
    InspectionResult.RESULT_NA,
}


def stamp(dt):
    if dt is None:
        return ""
    return date_format(timezone.localtime(dt), "M j, H:i")


def corrective_for(alert):
    try:
        return alert.action
    except CorrectiveAction.DoesNotExist:
        return None


def resolution_label(alert):
    if alert.resolved_at is None:
        return ""
    when = stamp(alert.resolved_at)
    if alert.resolved_inspection_id:
        return f"Resolved {when} by a passing round"
    action = corrective_for(alert)
    if action is not None and action.closed_by_id:
        return f"Closed {when} by {action.closed_by.username}"
    if alert.resolved_by_id:
        return f"Resolved {when} by {alert.resolved_by.username}"
    return f"Resolved {when}"


def alert_payload(alert):
    return {
        "id": alert.id,
        "message": alert.message,
        "severity": alert.severity,
        "severity_label": alert.get_severity_display(),
        "equipment": alert.equipment.name,
        "code": alert.equipment.code,
        "when": stamp(alert.created_at),
        "seen": alert.acknowledged_at is not None,
        "resolved": alert.resolved_at is not None,
        "resolved_label": resolution_label(alert),
        "action_url": f"/alerts/{alert.pk}/",
        "seen_label": (
            f"Seen by {alert.acknowledged_by.username} · {stamp(alert.acknowledged_at)}"
            if alert.acknowledged_at and alert.acknowledged_by_id
            else ""
        ),
        "link_label": "View inspection" if alert.inspection_id else "View machine",
        "ack_url": f"/alerts/{alert.pk}/acknowledge/",
        "href": (
            f"/inspections/{alert.inspection_id}/"
            if alert.inspection_id
            else f"/equipment/{alert.equipment_id}/"
        ),
    }


def live_payload(user):
    get_role(user)

    def machines():
        return list(
            active_equipment().filter(site_id__in=assigned_site_ids(user)).select_related("site")
        )

    def alerts():
        return list(
            Alert.objects.unresolved()
            .filter(equipment__site_id__in=assigned_site_ids(user))
            .select_related("equipment", "acknowledged_by")
            .annotate(open_total=Window(expression=Count("pk")))[:5]
        )

    def inspections():
        return list(
            Inspection.objects.filter(equipment__site_id__in=assigned_site_ids(user)).select_related(
                "equipment", "equipment__site", "inspector"
            )[:5]
        )

    machine_rows, alert_rows, inspection_rows = run_together([machines, alerts, inspections])
    open_alerts = alert_rows[0].open_total if alert_rows else 0
    counts = {
        Equipment.STATUS_OPERATIONAL: 0,
        Equipment.STATUS_WARNING: 0,
        Equipment.STATUS_CRITICAL: 0,
        Equipment.STATUS_OFFLINE: 0,
    }
    for machine in machine_rows:
        if machine.status in counts:
            counts[machine.status] += 1
    due, overdue = schedule_rows(None, machines=machine_rows)
    alerts = alert_rows
    inspections = inspection_rows

    return {
        "counts": counts,
        "due_today": due[:5],
        "due_today_count": len(due),
        "overdue": overdue[:5],
        "overdue_count": len(overdue),
        "open_alerts": open_alerts,
        "alerts": [alert_payload(alert) for alert in alerts],
        "inspections": [
            {
                "id": inspection.id,
                "equipment": inspection.equipment.name,
                "code": inspection.equipment.code,
                "site": inspection.equipment.site.name,
                "result": inspection.overall_result,
                "result_label": inspection.get_overall_result_display(),
                "inspector": inspection.inspector.get_full_name() or inspection.inspector.username,
                "when": stamp(inspection.submitted_at),
                "href": f"/inspections/{inspection.id}/",
            }
            for inspection in inspections
        ],
        "updated_at": stamp(timezone.now()),
    }


@login_required
def push_key(request):
    public_key = settings.VAPID_PUBLIC_KEY
    return JsonResponse({"enabled": bool(public_key), "publicKey": public_key})


@login_required
@require_POST
def push_subscribe(request):
    if not _can_supervise(request.user):
        return JsonResponse({"error": "Only a supervisor or admin can turn on phone alerts."}, status=403)
    try:
        payload = json.loads(request.body.decode() or "{}")
        endpoint = payload["endpoint"]
        keys = payload["keys"]
        p256dh = keys["p256dh"]
        auth = keys["auth"]
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        return JsonResponse({"error": "Send a browser push subscription."}, status=400)
    PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={"user": request.user, "p256dh": p256dh, "auth": auth},
    )
    return HttpResponse(status=204)


def service_worker(request):
    script = Path(settings.BASE_DIR) / "monitoring" / "static" / "monitoring" / "sw.js"
    response = HttpResponse(script.read_text(), content_type="application/javascript")
    response["Cache-Control"] = "no-cache"
    response["Service-Worker-Allowed"] = "/"
    return response


@login_required
def dashboard(request):
    payload = live_payload(request.user)
    request.user._open_alert_count = payload["open_alerts"]
    return render(
        request,
        "monitoring/dashboard.html",
        {"live": payload, "role_label": dict(Profile.ROLE_CHOICES).get(get_role(request.user), "")},
    )


def alerts_live_payload(request):
    get_role(request.user)
    show_all = (request.GET.get("state") or "open") == "all"

    def build():
        alerts = Alert.objects.filter(equipment__site_id__in=assigned_site_ids(request.user)).select_related(
            "equipment", "inspection", "acknowledged_by", "resolved_by", "action", "action__closed_by"
        )
        if not show_all:
            alerts = alerts.unresolved()
        return alerts

    if show_all:
        page, open_alerts = run_together(
            [lambda: paired_page(request, build), lambda: open_alert_count(request.user)]
        )
    else:
        page = paired_page(request, build)
        open_alerts = page.paginator.count
    return {
        "open_alerts": open_alerts,
        "can_ack": get_role(request.user) in {Profile.ROLE_SUPERVISOR, Profile.ROLE_ADMIN},
        "alerts": [alert_payload(alert) for alert in page],
        "updated_at": stamp(timezone.now()),
    }


@login_required
def live_status(request):
    if request.GET.get("view") == "alerts":
        payload = alerts_live_payload(request)
    else:
        payload = live_payload(request.user)
    response = JsonResponse(payload)
    response["Cache-Control"] = "no-store"
    return response


@login_required
def site_list(request):
    sites = _with_nav_count(
        request.user,
        lambda: list(
            Site.objects.active()
            .filter(pk__in=assigned_site_ids(request.user))
            .annotate(machine_count=Count("equipment", filter=Q(equipment__archived_at__isnull=True)))
        ),
    )
    return render(request, "monitoring/sites.html", {"sites": sites})


@login_required
def site_detail(request, pk):
    def load():
        site = get_object_or_404(Site.objects.filter(pk__in=assigned_site_ids(request.user)), pk=pk)
        return site, list(site.equipment.active())

    site, equipment = _with_nav_count(request.user, load)
    return render(request, "monitoring/site_detail.html", {"site": site, "equipment": equipment})


@login_required
def equipment_detail(request, pk):
    get_role(request.user)
    equipment, inspections, open_alerts = run_together(
        [
            lambda: get_object_or_404(
                Equipment.objects.select_related("site").filter(site_id__in=assigned_site_ids(request.user)),
                pk=pk,
            ),
            lambda: paired_page(
                request,
                lambda: Inspection.objects.filter(equipment_id=pk).select_related("inspector"),
            ),
            lambda: open_alert_count(request.user),
        ]
    )
    request.user._open_alert_count = open_alerts
    return render(
        request,
        "monitoring/equipment_detail.html",
        {
            "equipment": equipment,
            "inspections": inspections,
            "can_hold": get_role(request.user) in {Profile.ROLE_SUPERVISOR, Profile.ROLE_ADMIN},
            "can_inspect": equipment.archived_at is None and equipment.site.archived_at is None,
            "schedule_label": {
                "due": "Due today",
                "overdue": "Overdue",
                "scheduled": "On schedule",
            }[schedule_state(equipment)],
        },
    )


@login_required
def equipment_qr(request, pk):
    equipment = get_object_or_404(
        Equipment.objects.filter(site_id__in=assigned_site_ids(request.user)),
        pk=pk,
    )
    target = request.build_absolute_uri(f"/inspect/new/?equipment={equipment.pk}")
    image = qrcode.make(target)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    response = HttpResponse(buffer.getvalue(), content_type="image/png")
    response["Cache-Control"] = "private, max-age=86400"
    return response


@login_required
def machine_list(request):
    status = request.GET.get("status") or ""
    if status not in dict(Equipment.STATUS_CHOICES):
        status = ""

    def load():
        machines = active_equipment().filter(site_id__in=assigned_site_ids(request.user)).select_related("site")
        if status:
            machines = machines.filter(status=status)
        return list(machines)

    machines = _with_nav_count(request.user, load)
    return render(
        request,
        "monitoring/machines.html",
        {"machines": machines, "status": status, "statuses": Equipment.STATUS_CHOICES},
    )


@login_required
def trends(request):
    get_role(request.user)
    report, open_alerts = run_together(
        [
            lambda: trend_report(assigned_site_ids(request.user)),
            lambda: open_alert_count(request.user),
        ]
    )
    request.user._open_alert_count = open_alerts
    return render(request, "monitoring/trends.html", report)


@login_required
def schedule(request):
    due, overdue = _with_nav_count(request.user, lambda: schedule_rows(assigned_site_ids(request.user)))
    return render(request, "monitoring/schedule.html", {"due": due, "overdue": overdue})


@login_required
def inspect_new(request):
    equipment_list = _with_nav_count(
        request.user,
        lambda: list(
            active_equipment()
            .filter(site_id__in=assigned_site_ids(request.user))
            .select_related("site", "template")
        ),
    )
    selected_id = request.POST.get("equipment") or request.GET.get("equipment") or ""
    selected = None
    if selected_id:
        selected = next((machine for machine in equipment_list if str(machine.pk) == str(selected_id)), None)
    template = selected.template if selected else None
    items = list(template.items.active()) if template else []

    errors = []
    posted = {}
    if request.method == "POST":
        if selected is None:
            errors.append("Choose a machine before submitting the check.")
        if selected is not None and not items:
            errors.append("This checklist has no items yet. An admin needs to add some.")
        payload = []
        for item in items:
            result = request.POST.get(f"result_{item.id}", "")
            note = request.POST.get(f"note_{item.id}", "").strip()
            posted[item.id] = {"result": result, "note": note}
            if result not in RESULT_VALUES:
                errors.append(f"Mark “{item.text}” as Pass, Fail, or N/A.")
            else:
                payload.append({"item": item, "result": result, "note": note})
        critical_failed = any(
            request.POST.get(f"result_{item.id}") == InspectionResult.RESULT_FAIL and item.is_critical
            for item in items
        )
        photos = []
        uploads = request.FILES.getlist("photo")
        if critical_failed and not uploads:
            errors.append("A critical fail needs at least one photo.")
        for uploaded in uploads:
            try:
                photos.append(ImageField().clean(uploaded))
            except ValidationError:
                errors.append("Attach image files only, or leave the photo empty.")
        if not errors and selected is not None:
            inspection = record_inspection(
                equipment=selected,
                inspector=request.user,
                template=template,
                item_payload=payload,
                notes=request.POST.get("notes", "").strip(),
                photos=photos,
            )
            messages.success(request, "Inspection saved. The dashboard will pick it up on the next refresh.")
            return redirect("inspection_detail", pk=inspection.pk)

    for item in items:
        saved = posted.get(item.id, {})
        item.posted_result = saved.get("result", "")
        item.posted_note = saved.get("note", "")

    return render(
        request,
        "monitoring/inspect_new.html",
        {
            "template": template,
            "items": items,
            "equipment_list": equipment_list,
            "selected": selected,
            "errors": errors,
            "notes": request.POST.get("notes", "") if request.method == "POST" else "",
        },
    )


@login_required
def inspection_detail(request, pk):
    def load():
        inspection = get_object_or_404(
            Inspection.objects.select_related("equipment", "equipment__site", "inspector", "template").filter(
                equipment__site_id__in=assigned_site_ids(request.user)
            ),
            pk=pk,
        )
        return inspection, list(inspection.results.select_related("item")), list(inspection.photos.all())

    inspection, results, photos = _with_nav_count(request.user, load)
    return render(
        request,
        "monitoring/inspection_detail.html",
        {"inspection": inspection, "results": results, "photos": photos},
    )


def _digits(value):
    value = value or ""
    return value if value.isdigit() else ""


def _start_of_day(day):
    moment = datetime.combine(day, time.min)
    if settings.USE_TZ and timezone.is_naive(moment):
        return timezone.make_aware(moment, timezone.get_current_timezone())
    return moment


def _inspection_filters(request):
    result = request.GET.get("result") or ""
    if result not in {Inspection.RESULT_PASS, Inspection.RESULT_FAIL}:
        result = ""
    return {
        "site": _digits(request.GET.get("site")),
        "equipment": _digits(request.GET.get("equipment")),
        "result": result,
        "inspector": _digits(request.GET.get("inspector")),
        "from": parse_date(request.GET.get("from") or ""),
        "to": parse_date(request.GET.get("to") or ""),
    }


def _filtered_inspections(user, filters):
    inspections = Inspection.objects.filter(equipment__site_id__in=assigned_site_ids(user)).select_related(
        "equipment", "equipment__site", "inspector"
    )
    if filters["site"]:
        inspections = inspections.filter(equipment__site_id=int(filters["site"]))
    if filters["equipment"]:
        inspections = inspections.filter(equipment_id=int(filters["equipment"]))
    if filters["result"]:
        inspections = inspections.filter(overall_result=filters["result"])
    if filters["inspector"]:
        inspections = inspections.filter(inspector_id=int(filters["inspector"]))
    if filters["from"]:
        inspections = inspections.filter(submitted_at__gte=_start_of_day(filters["from"]))
    if filters["to"]:
        inspections = inspections.filter(submitted_at__lt=_start_of_day(filters["to"]) + timedelta(days=1))
    return inspections


def _inspector_choices(user):
    site_ids = assigned_site_ids(user)
    return list(
        User.objects.filter(
            Q(inspections__equipment__site_id__in=site_ids) | Q(profile__sites__in=site_ids)
        )
        .distinct()
        .order_by("first_name", "last_name", "username")
    )


@login_required
def inspection_list(request):
    get_role(request.user)
    filters = _inspection_filters(request)

    def build():
        return _filtered_inspections(request.user, filters)

    inspections, sites, equipment_list, inspectors, open_alerts = run_together(
        [
            lambda: paired_page(request, build),
            lambda: list(Site.objects.filter(pk__in=assigned_site_ids(request.user))),
            lambda: list(
                Equipment.objects.filter(site_id__in=assigned_site_ids(request.user)).select_related("site")
            ),
            lambda: _inspector_choices(request.user),
            lambda: open_alert_count(request.user),
        ]
    )
    request.user._open_alert_count = open_alerts
    return render(
        request,
        "monitoring/inspections.html",
        {
            "inspections": inspections,
            "sites": sites,
            "equipment_list": equipment_list,
            "inspectors": inspectors,
            "filters": filters,
        },
    )


@login_required
def inspection_export(request):
    filters = _inspection_filters(request)
    rows = _filtered_inspections(request.user, filters)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="inspections.csv"'
    writer = csv.writer(response)
    writer.writerow(["submitted_at", "site", "machine_code", "machine", "inspector", "result", "notes"])
    for inspection in rows.iterator(chunk_size=500):
        submitted = timezone.localtime(inspection.submitted_at)
        inspector = inspection.inspector.get_full_name() or inspection.inspector.username
        writer.writerow(
            [
                submitted.strftime("%Y-%m-%d %H:%M"),
                inspection.equipment.site.name,
                inspection.equipment.code,
                inspection.equipment.name,
                inspector,
                inspection.overall_result,
                inspection.notes,
            ]
        )
    return response


@login_required
def protected_media(request, path):
    """Serve an uploaded photo when debug is off.

    The file has to belong to an inspection or a close-out on a site this
    person can see. Anything else, including a guessed path, is a 404.
    """
    normalized = path.lstrip("/")
    site_ids = assigned_site_ids(request.user)
    allowed = (
        InspectionPhoto.objects.filter(
            image=normalized,
            inspection__equipment__site_id__in=site_ids,
        ).exists()
        or CorrectiveAction.objects.filter(
            photo=normalized,
            alert__equipment__site_id__in=site_ids,
        ).exists()
    )
    if not allowed:
        raise Http404("Photo not found.")
    response = serve(request, normalized, document_root=settings.MEDIA_ROOT)
    response["Cache-Control"] = "private, max-age=3600"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _scoped_alert(request, pk):
    return get_object_or_404(
        Alert.objects.filter(equipment__site_id__in=assigned_site_ids(request.user)).select_related(
            "equipment",
            "equipment__site",
            "inspection",
            "acknowledged_by",
            "resolved_by",
            "action",
            "action__assignee",
            "action__closed_by",
        ),
        pk=pk,
    )


def _can_supervise(user):
    return get_role(user) in {Profile.ROLE_SUPERVISOR, Profile.ROLE_ADMIN}


def _render_alert(request, alert, errors=None, fix_note=""):
    action = corrective_for(alert)
    people = _with_nav_count(
        request.user,
        lambda: list(User.objects.filter(is_active=True).order_by("username")),
    )
    assign_form = AssignActionForm()
    _set_choices(
        assign_form,
        assignee=_choices(people, lambda person: person.get_full_name() or person.username, blank=True),
    )
    return render(
        request,
        "monitoring/alert_detail.html",
        {
            "alert": alert,
            "action": action,
            "assign_form": assign_form,
            "can_assign": _can_supervise(request.user) and alert.resolved_at is None,
            "can_close": (
                action is not None
                and action.closed_at is None
                and alert.resolved_at is None
                and (action.assignee_id == request.user.id or _can_supervise(request.user))
            ),
            "errors": errors or [],
            "fix_note": fix_note,
        },
    )


@login_required
def alert_detail(request, pk):
    return _render_alert(request, _scoped_alert(request, pk))


@login_required
@require_POST
def assign_alert(request, pk):
    alert = _scoped_alert(request, pk)
    if not _can_supervise(request.user) or alert.resolved_at is not None:
        messages.error(request, "Only a supervisor or admin can assign an open alert.")
        return redirect("alert_detail", pk=alert.pk)
    form = AssignActionForm(request.POST)
    if not form.is_valid():
        return _render_alert(request, alert, errors=["Choose a person and a due date."])
    assign_corrective_action(
        alert=alert,
        assignee=form.cleaned_data["assignee"],
        due_on=form.cleaned_data["due_on"],
    )
    messages.success(request, "Corrective action assigned.")
    return redirect("alert_detail", pk=alert.pk)


@login_required
@require_POST
def close_alert(request, pk):
    alert = _scoped_alert(request, pk)
    action = corrective_for(alert)
    allowed = (
        action is not None
        and action.closed_at is None
        and alert.resolved_at is None
        and (action.assignee_id == request.user.id or _can_supervise(request.user))
    )
    if not allowed:
        messages.error(request, "This alert is not waiting on a corrective action you can close.")
        return redirect("alert_detail", pk=alert.pk)
    note = request.POST.get("fix_note", "").strip()
    upload = request.FILES.get("photo")
    if not note or upload is None:
        return _render_alert(request, alert, errors=["A close-out needs a note and a photo."], fix_note=note)
    try:
        photo = ImageField().clean(upload)
    except ValidationError:
        return _render_alert(request, alert, errors=["Attach an image file for the close-out photo."], fix_note=note)
    close_corrective_action(alert=alert, user=request.user, fix_note=note, photo=photo)
    messages.success(request, "Corrective action closed. The machine status is unchanged until a passing round.")
    return redirect("alert_detail", pk=alert.pk)


@login_required
def alert_list(request):
    get_role(request.user)
    state = request.GET.get("state") or "open"
    if state != "all":
        state = "open"

    def build():
        alerts = Alert.objects.filter(equipment__site_id__in=assigned_site_ids(request.user)).select_related(
            "equipment", "inspection", "acknowledged_by", "resolved_by", "action", "action__closed_by"
        )
        if state != "all":
            alerts = alerts.unresolved()
        return alerts

    if state == "open":
        alerts = paired_page(request, build)
        request.user._open_alert_count = alerts.paginator.count
    else:
        alerts, open_alerts = run_together(
            [lambda: paired_page(request, build), lambda: open_alert_count(request.user)]
        )
        request.user._open_alert_count = open_alerts
    return render(
        request,
        "monitoring/alerts.html",
        {
            "alerts": alerts,
            "state": state,
            "can_ack": get_role(request.user) in {Profile.ROLE_SUPERVISOR, Profile.ROLE_ADMIN},
        },
    )


@login_required
@require_POST
def set_equipment_presence(request, pk):
    equipment = get_object_or_404(Equipment.objects.filter(site_id__in=assigned_site_ids(request.user)), pk=pk)
    if get_role(request.user) not in {Profile.ROLE_SUPERVISOR, Profile.ROLE_ADMIN}:
        messages.error(request, "Only a supervisor or admin can change an offline hold.")
        return redirect("equipment_detail", pk=equipment.pk)
    action = request.POST.get("action")
    if action == "hold":
        equipment.status = Equipment.STATUS_OFFLINE
        equipment.save(update_fields=["status"])
        messages.success(request, f"{equipment.code} is offline. Rounds will leave that hold in place.")
    elif action == "release" and equipment.status == Equipment.STATUS_OFFLINE:
        equipment.status = status_from_latest_inspection(equipment)
        equipment.save(update_fields=["status"])
        messages.success(request, f"Offline hold cleared. {equipment.code} is {equipment.get_status_display().lower()}.")
    return redirect("equipment_detail", pk=equipment.pk)


@login_required
@require_POST
def acknowledge_alert(request, pk):
    if get_role(request.user) not in {Profile.ROLE_SUPERVISOR, Profile.ROLE_ADMIN}:
        messages.error(request, "Only a supervisor or admin can acknowledge an alert.")
        return redirect("alert_list")
    alert = get_object_or_404(
        Alert.objects.filter(equipment__site_id__in=assigned_site_ids(request.user)),
        pk=pk,
    )
    if alert.acknowledged_at is None:
        alert.acknowledged_at = timezone.now()
        alert.acknowledged_by = request.user
        alert.save(update_fields=["acknowledged_at", "acknowledged_by"])
        messages.success(request, "Alert acknowledged.")
    return redirect("alert_list")




MANAGE_TABS = ("sites", "machines", "checklists", "people")
MANAGE_ACTION_TABS = {
    "site": "sites",
    "update_site": "sites",
    "archive_site": "sites",
    "equipment": "machines",
    "update_equipment": "machines",
    "archive_equipment": "machines",
    "template": "checklists",
    "item": "checklists",
    "update_item": "checklists",
    "archive_item": "checklists",
    "move_item": "checklists",
    "invite": "people",
    "role": "people",
    "reset_password": "people",
    "access": "people",
}


def _manage_redirect(tab):
    if tab in MANAGE_TABS:
        return redirect(f"{reverse('manage')}?tab={tab}")
    return redirect("manage")


@require_roles(Profile.ROLE_ADMIN)
def manage(request):
    default_template()
    site_form = SiteForm(prefix="site")
    equipment_form = EquipmentForm(prefix="equipment")
    template_form = ChecklistTemplateForm(prefix="template")
    item_form = ChecklistItemForm(prefix="item")
    access_form = SiteAccessForm()
    invite_form = InviteForm()
    site_error = equipment_error = item_error = None
    action = request.POST.get("action")
    requested_tab = (request.POST.get("tab") or request.GET.get("tab") or "").strip()
    active_tab = (
        requested_tab
        if requested_tab in MANAGE_TABS
        else MANAGE_ACTION_TABS.get(action, "sites")
    )

    if request.method == "POST":
        if action == "site":
            site_form = SiteForm(request.POST, prefix="site")
            saved, site_form = _keep_form(request, site_form, lambda site: f"Added site {site.name}.")
            if saved:
                return _manage_redirect(requested_tab)
        elif action == "update_site":
            site = get_object_or_404(Site, pk=request.POST.get("site_id"))
            bound = SiteForm(request.POST, instance=site, prefix=f"site-{site.pk}")
            saved, site_error = _keep_form(request, bound, lambda site: f"Updated {site.name}.")
            if saved:
                return _manage_redirect(requested_tab)
        elif action == "archive_site":
            site = get_object_or_404(Site, pk=request.POST.get("site_id"))
            archived = toggle_archive(site)
            messages.success(request, f"{site.name} {'archived' if archived else 'restored'}.")
            return _manage_redirect(requested_tab)
        elif action == "equipment":
            equipment_form = EquipmentForm(request.POST, prefix="equipment")
            saved, equipment_form = _keep_form(request, equipment_form, lambda machine: f"Added {machine.code}.")
            if saved:
                return _manage_redirect(requested_tab)
        elif action == "update_equipment":
            machine = get_object_or_404(Equipment, pk=request.POST.get("equipment_id"))
            bound = EquipmentForm(request.POST, instance=machine, prefix=f"equipment-{machine.pk}")
            saved, equipment_error = _keep_form(request, bound, lambda machine: f"Updated {machine.code}.")
            if saved:
                return _manage_redirect(requested_tab)
        elif action == "archive_equipment":
            machine = get_object_or_404(Equipment, pk=request.POST.get("equipment_id"))
            archived = toggle_archive(machine)
            messages.success(request, f"{machine.code} {'archived' if archived else 'restored'}.")
            return _manage_redirect(requested_tab)
        elif action == "template":
            template_form = ChecklistTemplateForm(request.POST, prefix="template")
            saved, template_form = _keep_form(
                request, template_form, lambda created: f"Added checklist {created.name}."
            )
            if saved:
                return _manage_redirect(requested_tab)
        elif action == "item":
            item_form = ChecklistItemForm(request.POST, prefix="item")
            if item_form.is_valid():
                item = item_form.save(commit=False)
                last = item.template.items.order_by("-order").first()
                item.order = (last.order + 1) if last else 1
                item.save()
                messages.success(request, "Checklist item added.")
                return _manage_redirect(requested_tab)
        elif action == "update_item":
            item = get_object_or_404(ChecklistItem, pk=request.POST.get("item_id"))
            original_template_id = item.template_id
            bound = ChecklistItemForm(request.POST, instance=item, prefix=f"item-{item.pk}")
            if bound.is_valid():
                updated = bound.save(commit=False)
                if updated.template_id != original_template_id:
                    last = updated.template.items.order_by("-order").first()
                    updated.order = (last.order + 1) if last else 1
                updated.save()
                messages.success(request, "Checklist item updated.")
                return _manage_redirect(requested_tab)
            item_error = bound
        elif action == "archive_item":
            item = get_object_or_404(ChecklistItem, pk=request.POST.get("item_id"))
            archived = toggle_archive(item)
            messages.success(request, f"Checklist line {'archived' if archived else 'restored'}.")
            return _manage_redirect(requested_tab)
        elif action == "move_item":
            item = get_object_or_404(ChecklistItem, pk=request.POST.get("item_id"))
            move_checklist_item(item, request.POST.get("direction"))
            return _manage_redirect(requested_tab)
        elif action == "access":
            access_form = SiteAccessForm(request.POST)
            if access_form.is_valid():
                person = access_form.cleaned_data["user"]
                person.profile.sites.set(access_form.cleaned_data["sites"])
                messages.success(request, f"Updated site access for {person.username}.")
                return _manage_redirect(requested_tab)
        elif action == "invite":
            invite_form = InviteForm(request.POST)
            if invite_form.is_valid():
                person = invite_user(
                    username=invite_form.cleaned_data["username"],
                    email=invite_form.cleaned_data["email"],
                    first_name=invite_form.cleaned_data["first_name"],
                    role=invite_form.cleaned_data["role"],
                    sites=invite_form.cleaned_data["sites"],
                )
                if send_password_link(request, person):
                    messages.success(request, f"Invited {person.username}. A password link is on its way.")
                else:
                    messages.error(request, f"Created {person.username}, but the password email did not send.")
                return _manage_redirect(requested_tab)
        elif action == "role":
            person = get_object_or_404(User.objects.select_related("profile"), pk=request.POST.get("user_id"))
            role = request.POST.get("role")
            if role not in dict(Profile.ROLE_CHOICES):
                messages.error(request, "Choose a real role.")
            elif person.pk == request.user.pk and role != Profile.ROLE_ADMIN:
                messages.error(request, "You cannot remove your own admin access.")
            else:
                person.profile.role = role
                person.profile.save(update_fields=["role"])
                messages.success(request, f"{person.username} is now {person.profile.get_role_display().lower()}.")
            return _manage_redirect(requested_tab)
        elif action == "reset_password":
            person = get_object_or_404(User, pk=request.POST.get("user_id"))
            if send_password_link(request, person):
                messages.success(request, f"Password link sent to {person.email}.")
            else:
                messages.error(request, f"{person.username} needs an email address before a link can be sent.")
            return _manage_redirect(requested_tab)

    def load_manage():
        return run_together(
            [
                lambda: list(Site.objects.all()),
                lambda: list(Equipment.objects.select_related("site", "template")),
                lambda: list(
                    ChecklistItem.objects.select_related("template").order_by("template_id", "order", "id")
                ),
                lambda: list(ChecklistTemplate.objects.order_by("id")),
                lambda: list(
                    User.objects.select_related("profile").prefetch_related("profile__sites").order_by("username")
                ),
            ]
        )

    sites, machines, items, templates, staff = _with_nav_count(request.user, load_manage)
    site_choices = _choices(sites, lambda site: site.name, blank=True)
    template_choices = _choices(templates, lambda template: template.name, blank=True)
    site_checks = _choices(sites, lambda site: site.name)
    user_choices = _choices(
        staff,
        lambda person: (
            f"{person.username} ({person.profile.get_role_display()})"
            if getattr(person, "profile", None) is not None
            else person.username
        ),
        blank=True,
    )
    _set_choices(equipment_form, site=site_choices, template=template_choices)
    equipment_edit_forms = _instance_forms(machines, EquipmentForm, "equipment", equipment_error)
    for form in equipment_edit_forms:
        _set_choices(form, site=site_choices, template=template_choices)
    item_edit_forms = _instance_forms(items, ChecklistItemForm, "item", item_error)
    _set_choices(item_form, template=template_choices)
    for form in item_edit_forms:
        _set_choices(form, template=template_choices)
    _set_choices(access_form, user=user_choices, sites=site_checks)
    _set_choices(invite_form, sites=site_checks)
    return render(
        request,
        "monitoring/manage.html",
        {
            "site_form": site_form,
            "equipment_form": equipment_form,
            "template_form": template_form,
            "item_form": item_form,
            "site_edit_forms": _instance_forms(sites, SiteForm, "site", site_error),
            "equipment_edit_forms": equipment_edit_forms,
            "item_edit_forms": item_edit_forms,
            "access_form": access_form,
            "invite_form": invite_form,
            "roles": Profile.ROLE_CHOICES,
            "staff": staff,
            "active_tab": active_tab,
            "sites_count": len(sites),
            "machines_count": len(machines),
            "templates_count": len(templates),
            "staff_count": len(staff),
        },
    )


def _keep_form(request, form, success):
    if form.is_valid():
        saved = form.save()
        messages.success(request, success(saved))
        return True, form
    return False, form


def _instance_forms(rows, form_class, prefix, error_form):
    forms = []
    for row in rows:
        if error_form is not None and error_form.instance.pk == row.pk:
            forms.append(error_form)
        else:
            forms.append(form_class(instance=row, prefix=f"{prefix}-{row.pk}"))
    return forms
