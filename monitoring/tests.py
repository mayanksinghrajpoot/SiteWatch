import io
import json
import re
from datetime import datetime, time, timedelta

from django.contrib.auth.models import User
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from django.utils.formats import date_format
from PIL import Image

from monitoring.models import (
    Alert,
    ChecklistItem,
    ChecklistTemplate,
    CorrectiveAction,
    Equipment,
    Inspection,
    Profile,
    PushSubscription,
    Site,
)
from monitoring.services import assign_corrective_action, close_corrective_action, record_inspection


def response_body(response):
    if getattr(response, "streaming", False):
        return b"".join(response.streaming_content)
    return response.content


def tiny_png():
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (180, 40, 30)).save(buffer, format="PNG")
    return SimpleUploadedFile("leak.png", buffer.getvalue(), content_type="image/png")


class InspectionFlowTests(TestCase):
    def setUp(self):
        self.inspector = User.objects.create_user("inspector", password="demo1234")
        self.inspector.profile.role = Profile.ROLE_INSPECTOR
        self.inspector.profile.save()
        self.supervisor = User.objects.create_user("supervisor", password="demo1234")
        self.supervisor.profile.role = Profile.ROLE_SUPERVISOR
        self.supervisor.profile.save()
        site = Site.objects.create(name="North Plant", address="14 Foundry Road")
        self.template = ChecklistTemplate.objects.create(name="Standard equipment check")
        self.machine = Equipment.objects.create(
            site=site, name="Boiler B-12", code="B-12", template=self.template
        )
        self.inspector.profile.sites.add(site)
        self.supervisor.profile.sites.add(site)
        self.critical = ChecklistItem.objects.create(
            template=self.template, text="No visible leaks or drips", is_critical=True, order=1
        )
        self.minor = ChecklistItem.objects.create(
            template=self.template, text="Labels and tags are readable", is_critical=False, order=2
        )

    def test_critical_fail_opens_alert_and_pass_clears_status(self):
        failed = record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "fail", "note": "Drip at the flange"},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="Round 1",
            photos=[tiny_png()],
        )
        self.machine.refresh_from_db()
        self.assertEqual(failed.overall_result, Inspection.RESULT_FAIL)
        self.assertEqual(self.machine.status, Equipment.STATUS_CRITICAL)
        self.assertEqual(failed.photos.count(), 1)
        self.assertTrue(Alert.objects.filter(equipment=self.machine, acknowledged_at__isnull=True).exists())

        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "pass", "note": ""},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="",
            photos=None,
        )
        self.machine.refresh_from_db()
        self.assertEqual(self.machine.status, Equipment.STATUS_OPERATIONAL)
        failed_alert = Alert.objects.get(inspection=failed)
        self.assertIsNotNone(failed_alert.resolved_at)
        self.assertEqual(failed_alert.resolved_inspection.overall_result, Inspection.RESULT_PASS)
        self.assertIsNone(failed_alert.acknowledged_at)
        self.assertFalse(Alert.objects.unresolved().filter(equipment=self.machine).exists())

    def test_acknowledge_marks_seen_and_leaves_status_and_alert_open(self):
        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "fail", "note": ""},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="",
            photos=None,
        )
        self.machine.refresh_from_db()
        alert = Alert.objects.get(equipment=self.machine)
        self.client.login(username="supervisor", password="demo1234")
        self.client.post(f"/alerts/{alert.pk}/acknowledge/")
        alert.refresh_from_db()
        self.machine.refresh_from_db()
        self.assertIsNotNone(alert.acknowledged_at)
        self.assertIsNone(alert.resolved_at)
        self.assertEqual(self.machine.status, Equipment.STATUS_CRITICAL)
        self.client.login(username="inspector", password="demo1234")
        payload = self.client.get("/api/live-status/").json()
        self.assertEqual(payload["open_alerts"], 1)
        self.assertEqual(payload["counts"]["critical"], 1)

    def test_offline_hold_survives_rounds_until_a_supervisor_clears_it(self):
        self.machine.status = Equipment.STATUS_OFFLINE
        self.machine.save(update_fields=["status"])
        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "fail", "note": ""},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="",
            photos=None,
        )
        self.machine.refresh_from_db()
        self.assertEqual(self.machine.status, Equipment.STATUS_OFFLINE)
        self.assertTrue(Alert.objects.unresolved().filter(equipment=self.machine).exists())

        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "pass", "note": ""},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="",
            photos=None,
        )
        self.machine.refresh_from_db()
        self.assertEqual(self.machine.status, Equipment.STATUS_OFFLINE)
        self.assertFalse(Alert.objects.unresolved().filter(equipment=self.machine).exists())

        self.client.login(username="inspector", password="demo1234")
        blocked = self.client.post(f"/equipment/{self.machine.pk}/presence/", {"action": "release"})
        self.assertRedirects(blocked, f"/equipment/{self.machine.pk}/")
        self.machine.refresh_from_db()
        self.assertEqual(self.machine.status, Equipment.STATUS_OFFLINE)

        self.client.login(username="supervisor", password="demo1234")
        released = self.client.post(f"/equipment/{self.machine.pk}/presence/", {"action": "release"})
        self.assertRedirects(released, f"/equipment/{self.machine.pk}/")
        self.machine.refresh_from_db()
        self.assertEqual(self.machine.status, Equipment.STATUS_OPERATIONAL)

    def test_live_status_and_acknowledge_permissions(self):
        self.client.login(username="inspector", password="demo1234")
        response = self.client.get("/api/live-status/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["counts"]["operational"], 1)

        blocked = self.client.post("/alerts/1/acknowledge/")
        self.assertEqual(blocked.status_code, 302)

        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "fail", "note": ""},
                {"item": self.minor, "result": "na", "note": ""},
            ],
            notes="",
            photos=None,
        )
        alert = Alert.objects.get(equipment=self.machine)
        self.client.login(username="supervisor", password="demo1234")
        acknowledged = self.client.post(f"/alerts/{alert.pk}/acknowledge/")
        self.assertRedirects(acknowledged, "/alerts/")
        alert.refresh_from_db()
        self.assertIsNotNone(alert.acknowledged_at)
        self.assertEqual(alert.acknowledged_by, self.supervisor)

    def test_inspect_loads_the_checklist_for_the_chosen_machine(self):
        forklift_template = ChecklistTemplate.objects.create(name="Forklift check")
        fork_item = ChecklistItem.objects.create(
            template=forklift_template, text="Forks sit level", is_critical=True, order=1
        )
        forklift = Equipment.objects.create(
            site=self.machine.site,
            name="Forklift FL-9",
            code="FL-9",
            template=forklift_template,
        )
        self.client.login(username="inspector", password="demo1234")
        boiler = self.client.get(f"/inspect/new/?equipment={self.machine.pk}")
        self.assertContains(boiler, "No visible leaks or drips")
        self.assertNotContains(boiler, "Forks sit level")
        forklift_page = self.client.get(f"/inspect/new/?equipment={forklift.pk}")
        self.assertContains(forklift_page, "Forks sit level")
        self.assertNotContains(forklift_page, "No visible leaks or drips")
        posted = self.client.post(
            "/inspect/new/",
            {"equipment": forklift.pk, f"result_{fork_item.pk}": "pass", "notes": ""},
        )
        self.assertRedirects(posted, f"/inspections/{forklift.inspections.get().pk}/")
        self.assertEqual(forklift.inspections.get().template, forklift_template)

    def test_critical_fail_requires_a_photo_and_keeps_every_upload(self):
        self.client.login(username="inspector", password="demo1234")
        missing = self.client.post(
            "/inspect/new/",
            {
                "equipment": self.machine.pk,
                f"result_{self.critical.pk}": "fail",
                f"result_{self.minor.pk}": "pass",
            },
        )
        self.assertEqual(missing.status_code, 200)
        self.assertContains(missing, "A critical fail needs at least one photo.")
        self.assertEqual(Inspection.objects.count(), 0)
        saved = self.client.post(
            "/inspect/new/",
            {
                "equipment": self.machine.pk,
                f"result_{self.critical.pk}": "fail",
                f"result_{self.minor.pk}": "pass",
                "photo": [tiny_png(), tiny_png()],
            },
        )
        inspection = Inspection.objects.get()
        self.assertRedirects(saved, f"/inspections/{inspection.pk}/")
        self.assertEqual(inspection.photos.count(), 2)

    def test_history_pages_keep_older_rounds(self):
        for _ in range(11):
            record_inspection(
                equipment=self.machine,
                inspector=self.inspector,
                template=self.template,
                item_payload=[
                    {"item": self.critical, "result": "pass", "note": ""},
                    {"item": self.minor, "result": "pass", "note": ""},
                ],
                notes="",
                photos=None,
            )
        for index in range(11):
            Alert.objects.create(
                equipment=self.machine,
                message=f"Paged alert {index}",
                severity=Alert.SEVERITY_WARNING,
            )
        self.client.login(username="inspector", password="demo1234")
        payload = self.client.get("/api/live-status/").json()
        self.assertEqual(len(payload["inspections"]), 5)
        self.assertContains(self.client.get("/inspections/?page=2"), "Page 2 of 2")
        self.assertContains(self.client.get(f"/equipment/{self.machine.pk}/?page=2"), "Page 2 of 2")
        self.assertContains(self.client.get("/inspections/?result=fail"), "No inspections match.")
        self.assertContains(self.client.get("/alerts/?page=2"), "Page 2 of 2")
        self.assertContains(self.client.get("/alerts/?state=all&page=2"), "Page 2 of 2")

    def test_history_filters_by_inspector_and_date_and_exports_csv(self):
        other = User.objects.create_user("leela", password="demo1234", first_name="Leela")
        other.profile.sites.add(self.machine.site)
        payload = [
            {"item": self.critical, "result": "pass", "note": ""},
            {"item": self.minor, "result": "pass", "note": ""},
        ]
        fresh = record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=payload,
            notes="Round today",
            photos=None,
        )
        old = record_inspection(
            equipment=self.machine,
            inspector=other,
            template=self.template,
            item_payload=payload,
            notes="Round old",
            photos=None,
        )
        today = timezone.localdate()
        old_day = today - timedelta(days=10)
        Inspection.objects.filter(pk=old.pk).update(
            submitted_at=timezone.make_aware(datetime.combine(old_day, time(15, 0)))
        )
        old.refresh_from_db()
        self.client.login(username="inspector", password="demo1234")
        query = f"inspector={self.inspector.pk}&from={today.isoformat()}&to={today.isoformat()}"
        page = self.client.get(f"/inspections/?{query}")
        self.assertContains(page, "Export CSV")
        self.assertContains(page, 'name="from"')
        self.assertContains(page, date_format(timezone.localtime(fresh.submitted_at), "M j, H:i"))
        self.assertNotContains(page, date_format(timezone.localtime(old.submitted_at), "M j, H:i"))
        self.assertEqual(page.content.decode().count("row-card"), 1)
        self.assertEqual(self.client.get("/inspections/?from=nope").status_code, 200)

        exported = self.client.get(f"/inspections/export.csv?{query}")
        self.assertEqual(exported["Content-Type"], "text/csv")
        self.assertIn("inspections.csv", exported["Content-Disposition"])
        text = exported.content.decode()
        self.assertIn("Round today", text)
        self.assertIn("B-12", text)
        self.assertNotIn("Round old", text)
        self.assertNotIn("Leela", text)

        outsider = User.objects.create_user("outsider", password="demo1234")
        self.client.login(username="outsider", password="demo1234")
        hidden = self.client.get("/inspections/export.csv")
        self.assertNotIn("B-12", hidden.content.decode())
        self.assertNotIn("Round today", hidden.content.decode())

    @override_settings(DEBUG=False)
    def test_uploaded_photos_load_when_debug_is_off(self):
        inspection = record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "fail", "note": ""},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="",
            photos=[tiny_png()],
        )
        photo = inspection.photos.get()
        url = photo.image.url
        self.assertTrue(url.startswith("/media/"))
        self.client.login(username="inspector", password="demo1234")
        detail = self.client.get(f"/inspections/{inspection.pk}/")
        self.assertContains(detail, f'src="{url}"')
        served = self.client.get(url)
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served["Content-Type"], "image/png")
        self.assertTrue(response_body(served).startswith(b"\x89PNG"))
        self.assertEqual(served["Cache-Control"], "private, max-age=3600")

        alert = Alert.objects.get(inspection=inspection)
        assign_corrective_action(alert=alert, assignee=self.inspector, due_on=timezone.localdate())
        action = close_corrective_action(
            alert=alert, user=self.inspector, fix_note="Flange tightened", photo=tiny_png()
        )
        close_out = self.client.get(action.photo.url)
        self.assertEqual(close_out.status_code, 200)
        self.assertTrue(response_body(close_out).startswith(b"\x89PNG"))

        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
        outsider = User.objects.create_user("outsider", password="demo1234")
        self.client.login(username="outsider", password="demo1234")
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(action.photo.url).status_code, 404)
        self.assertEqual(self.client.get("/media/inspections/../../settings.py").status_code, 404)

    def test_alerts_page_reads_the_live_feed(self):
        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "fail", "note": ""},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="",
            photos=None,
        )
        alert = Alert.objects.get()
        self.client.login(username="supervisor", password="demo1234")
        page = self.client.get("/alerts/")
        self.assertContains(page, 'data-live-view="alerts"')
        payload = self.client.get("/api/live-status/?view=alerts").json()
        self.assertTrue(payload["can_ack"])
        self.assertEqual(payload["alerts"][0]["ack_url"], f"/alerts/{alert.pk}/acknowledge/")
        self.client.login(username="inspector", password="demo1234")
        self.assertFalse(self.client.get("/api/live-status/?view=alerts").json()["can_ack"])

    def test_schedule_marks_due_and_overdue_without_looking_at_status(self):
        self.client.login(username="inspector", password="demo1234")
        never = self.client.get("/api/live-status/").json()
        self.assertEqual(never["overdue_count"], 1)
        self.assertEqual(never["overdue"][0]["code"], "B-12")
        self.assertEqual(never["due_today_count"], 0)
        self.assertContains(self.client.get("/schedule/"), "Boiler B-12")
        self.assertContains(self.client.get(f"/equipment/{self.machine.pk}/"), "Overdue")

        self.machine.status = Equipment.STATUS_OPERATIONAL
        self.machine.last_inspected_at = timezone.now() - timedelta(days=7)
        self.machine.save(update_fields=["status", "last_inspected_at"])
        due = self.client.get("/api/live-status/").json()
        self.assertEqual(due["due_today_count"], 1)
        self.assertEqual(due["overdue_count"], 0)

        self.machine.last_inspected_at = timezone.now() - timedelta(days=8)
        self.machine.save(update_fields=["last_inspected_at"])
        late = self.client.get("/api/live-status/").json()
        self.assertEqual(late["overdue_count"], 1)
        self.assertEqual(late["counts"]["operational"], 1)

        self.machine.archived_at = timezone.now()
        self.machine.save(update_fields=["archived_at"])
        hidden = self.client.get("/api/live-status/").json()
        self.assertEqual(hidden["overdue_count"], 0)

    def test_machine_page_offers_a_qr_code_for_its_checklist(self):
        self.client.login(username="inspector", password="demo1234")
        page = self.client.get(f"/equipment/{self.machine.pk}/")
        self.assertContains(page, f"/equipment/{self.machine.pk}/qr.png")
        image = self.client.get(f"/equipment/{self.machine.pk}/qr.png")
        self.assertEqual(image["Content-Type"], "image/png")
        self.assertTrue(image.content.startswith(b"\x89PNG"))

    def test_inspect_page_queues_a_round_when_the_network_drops(self):
        self.client.login(username="inspector", password="demo1234")
        page = self.client.get(f"/inspect/new/?equipment={self.machine.pk}")
        self.assertContains(page, "data-offline-queue")
        self.assertContains(page, "offline.js")
        self.assertContains(page, "/sw.js")
        worker = self.client.get("/sw.js")
        self.assertContains(worker, "sitewatch-shell")
        self.assertIn("javascript", worker["Content-Type"])

    def test_critical_alert_emails_supervisors_and_admins_only(self):
        self.supervisor.email = "lead@example.com"
        self.supervisor.save(update_fields=["email"])
        self.inspector.email = "walk@example.com"
        self.inspector.save(update_fields=["email"])
        admin = User.objects.create_user("boss", password="demo1234", email="boss@example.com")
        admin.profile.role = Profile.ROLE_ADMIN
        admin.profile.save(update_fields=["role"])
        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "fail", "note": ""},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="",
            photos=None,
        )
        recipients = [address for message in mail.outbox for address in message.to]
        self.assertIn("lead@example.com", recipients)
        self.assertIn("boss@example.com", recipients)
        self.assertNotIn("walk@example.com", recipients)
        mail.outbox.clear()
        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "pass", "note": ""},
                {"item": self.minor, "result": "fail", "note": ""},
            ],
            notes="",
            photos=None,
        )
        self.assertEqual(mail.outbox, [])

    def test_supervisor_can_register_a_phone_for_push(self):
        body = json.dumps({"endpoint": "https://push.example/1", "keys": {"p256dh": "key", "auth": "auth"}})
        self.client.login(username="inspector", password="demo1234")
        denied = self.client.post("/push/subscribe/", data=body, content_type="application/json")
        self.assertEqual(denied.status_code, 403)
        self.client.login(username="supervisor", password="demo1234")
        saved = self.client.post("/push/subscribe/", data=body, content_type="application/json")
        self.assertEqual(saved.status_code, 204)
        self.assertEqual(PushSubscription.objects.get().user, self.supervisor)
        self.assertContains(self.client.get("/"), "Phone alerts")

    def test_status_counts_link_to_a_filtered_machine_list_and_trends(self):
        self.machine.status = Equipment.STATUS_CRITICAL
        self.machine.save(update_fields=["status"])
        hidden = Equipment.objects.create(
            site=Site.objects.create(name="Other Depot", address="1 Side Street"),
            name="Hidden pump",
            code="H-1",
            template=self.template,
            status=Equipment.STATUS_CRITICAL,
        )
        self.client.login(username="inspector", password="demo1234")
        self.assertContains(self.client.get("/"), 'href="/machines/?status=critical"')
        self.assertContains(self.client.get("/machines/?status=critical"), "Boiler B-12")
        self.assertNotContains(self.client.get("/machines/?status=critical"), hidden.name)
        self.assertNotContains(self.client.get("/machines/?status=operational"), "Boiler B-12")

        failed = record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "fail", "note": ""},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="",
            photos=None,
        )
        alert = Alert.objects.get(inspection=failed)
        alert.acknowledged_at = alert.created_at + timedelta(hours=2)
        alert.acknowledged_by = self.supervisor
        alert.save(update_fields=["acknowledged_at", "acknowledged_by"])
        page = self.client.get("/trends/")
        self.assertContains(page, "Fail rate")
        self.assertContains(page, "B-12")
        self.assertContains(page, "100%")
        self.assertContains(page, "2.0 hours")
        self.assertNotContains(page, "Hidden pump")

    def test_a_saved_round_writes_a_structured_log_line(self):
        with self.assertLogs("monitoring.services", level="INFO") as captured:
            record_inspection(
                equipment=self.machine,
                inspector=self.inspector,
                template=self.template,
                item_payload=[
                    {"item": self.critical, "result": "pass", "note": ""},
                    {"item": self.minor, "result": "pass", "note": ""},
                ],
                notes="",
                photos=None,
            )
        self.assertTrue(any("event=inspection_recorded" in line and "equipment=B-12" in line for line in captured.output))

    def test_people_only_see_sites_they_are_assigned(self):
        other = Site.objects.create(name="Riverside Depot", address="8 Wharf Lane")
        pump = Equipment.objects.create(
            site=other,
            name="Pump P-3",
            code="P-3",
            template=self.template,
            status=Equipment.STATUS_CRITICAL,
        )
        Alert.objects.create(equipment=pump, message="Seal leak", severity=Alert.SEVERITY_CRITICAL)
        self.client.login(username="inspector", password="demo1234")
        self.assertContains(self.client.get("/sites/"), "North Plant")
        self.assertNotContains(self.client.get("/sites/"), "Riverside Depot")
        self.assertEqual(self.client.get(f"/sites/{other.pk}/").status_code, 404)
        self.assertEqual(self.client.get(f"/equipment/{pump.pk}/").status_code, 404)
        payload = self.client.get("/api/live-status/").json()
        self.assertEqual(payload["counts"]["critical"], 0)
        self.assertEqual(payload["open_alerts"], 0)
        admin = User.objects.create_user("admin", password="demo1234")
        admin.profile.role = Profile.ROLE_ADMIN
        admin.profile.save()
        self.client.login(username="admin", password="demo1234")
        self.assertContains(self.client.get("/sites/"), "Riverside Depot")
        self.assertEqual(self.client.get("/api/live-status/").json()["counts"]["critical"], 1)


class CorrectiveActionTests(TestCase):
    def setUp(self):
        InspectionFlowTests.setUp(self)

    def _open_alert(self):
        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "fail", "note": ""},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="",
            photos=[tiny_png()],
        )
        return Alert.objects.get()

    def test_owner_closes_with_a_note_and_photo_without_changing_status(self):
        alert = self._open_alert()
        self.client.login(username="inspector", password="demo1234")
        denied = self.client.post(
            f"/alerts/{alert.pk}/assign/",
            {"assignee": self.inspector.pk, "due_on": "2026-12-01"},
        )
        self.assertRedirects(denied, f"/alerts/{alert.pk}/")
        self.assertFalse(CorrectiveAction.objects.filter(alert=alert).exists())

        self.client.login(username="supervisor", password="demo1234")
        assigned = self.client.post(
            f"/alerts/{alert.pk}/assign/",
            {"assignee": self.inspector.pk, "due_on": "2026-12-01"},
        )
        self.assertRedirects(assigned, f"/alerts/{alert.pk}/")
        missing = self.client.post(f"/alerts/{alert.pk}/close/", {"fix_note": "Tightened the flange"})
        self.assertContains(missing, "A close-out needs a note and a photo.")
        closed = self.client.post(
            f"/alerts/{alert.pk}/close/",
            {"fix_note": "Tightened the flange", "photo": tiny_png()},
        )
        self.assertRedirects(closed, f"/alerts/{alert.pk}/")
        alert.refresh_from_db()
        self.machine.refresh_from_db()
        self.assertIsNotNone(alert.resolved_at)
        self.assertIsNone(alert.resolved_inspection_id)
        self.assertIsNone(alert.acknowledged_at)
        self.assertEqual(alert.resolved_by, self.supervisor)
        self.assertEqual(alert.action.assignee, self.inspector)
        self.assertTrue(alert.action.photo)
        self.assertEqual(self.machine.status, Equipment.STATUS_CRITICAL)
        self.assertFalse(Alert.objects.unresolved().filter(pk=alert.pk).exists())

    def test_passing_round_closes_an_assigned_action_without_acknowledgement(self):
        alert = self._open_alert()
        self.client.login(username="supervisor", password="demo1234")
        self.client.post(
            f"/alerts/{alert.pk}/assign/",
            {"assignee": self.inspector.pk, "due_on": "2026-12-01"},
        )
        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "pass", "note": ""},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="",
            photos=None,
        )
        alert.refresh_from_db()
        action = CorrectiveAction.objects.get(alert=alert)
        self.assertIsNotNone(alert.resolved_at)
        self.assertEqual(alert.resolved_inspection.overall_result, Inspection.RESULT_PASS)
        self.assertIsNone(alert.acknowledged_at)
        self.assertIsNotNone(action.closed_at)
        self.assertEqual(action.closed_by, self.inspector)


class ManageEditTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", password="demo1234")
        self.admin.profile.role = Profile.ROLE_ADMIN
        self.admin.profile.save()
        self.inspector = User.objects.create_user("inspector2", password="demo1234")
        self.template = ChecklistTemplate.objects.create(name="Standard equipment check")
        self.site = Site.objects.create(name="North Plant", address="14 Foundry Road")
        self.machine = Equipment.objects.create(
            site=self.site, name="Boiler B-12", code="B-12", template=self.template
        )
        self.first = ChecklistItem.objects.create(
            template=self.template, text="Guards and covers", is_critical=True, order=1
        )
        self.second = ChecklistItem.objects.create(
            template=self.template, text="Labels and tags", order=2
        )

    def test_admin_can_rename_reorder_and_archive(self):
        self.client.login(username="admin", password="demo1234")
        renamed = self.client.post(
            "/manage/",
            {
                "action": "update_site",
                "site_id": self.site.pk,
                f"site-{self.site.pk}-name": "North Works",
                f"site-{self.site.pk}-address": "14 Foundry Road",
            },
        )
        self.assertRedirects(renamed, "/manage/")
        self.site.refresh_from_db()
        self.assertEqual(self.site.name, "North Works")

        self.client.post(
            "/manage/",
            {"action": "move_item", "item_id": self.second.pk, "direction": "up"},
        )
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual(self.second.order, 1)
        self.assertEqual(self.first.order, 2)

        self.client.post("/manage/", {"action": "archive_item", "item_id": self.first.pk})
        page = self.client.get(f"/inspect/new/?equipment={self.machine.pk}")
        self.assertNotContains(page, "Guards and covers")
        self.assertContains(page, "Labels and tags")

        self.client.post("/manage/", {"action": "archive_site", "site_id": self.site.pk})
        self.site.refresh_from_db()
        self.assertIsNotNone(self.site.archived_at)
        listing = self.client.get("/sites/")
        self.assertContains(listing, "No sites yet.")
        self.assertEqual(self.client.get("/api/live-status/").json()["counts"]["operational"], 0)

    def test_inspector_cannot_open_manage(self):
        self.client.login(username="inspector2", password="demo1234")
        blocked = self.client.get("/manage/")
        self.assertContains(blocked, "Your role cannot open this page.", status_code=403)
        self.assertContains(blocked, "Dashboard", status_code=403)


class PeopleAdminTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", password="demo1234", email="admin@example.com")
        self.admin.profile.role = Profile.ROLE_ADMIN
        self.admin.profile.save()
        self.site = Site.objects.create(name="North Plant", address="14 Foundry Road")

    def test_invite_role_change_and_password_link(self):
        self.client.login(username="admin", password="demo1234")
        invited = self.client.post(
            "/manage/",
            {
                "action": "invite",
                "username": "rita",
                "email": "rita@example.com",
                "first_name": "Rita",
                "role": Profile.ROLE_INSPECTOR,
                "sites": [self.site.pk],
            },
        )
        self.assertRedirects(invited, "/manage/")
        rita = User.objects.get(username="rita")
        self.assertEqual(rita.first_name, "Rita")
        self.assertEqual(rita.profile.role, Profile.ROLE_INSPECTOR)
        self.assertEqual(list(rita.profile.sites.all()), [self.site])
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("rita@example.com", mail.outbox[0].to)

        changed = self.client.post(
            "/manage/",
            {"action": "role", "user_id": rita.pk, "role": Profile.ROLE_SUPERVISOR},
        )
        self.assertRedirects(changed, "/manage/")
        rita.profile.refresh_from_db()
        self.assertEqual(rita.profile.role, Profile.ROLE_SUPERVISOR)

        kept = self.client.post(
            "/manage/",
            {"action": "role", "user_id": self.admin.pk, "role": Profile.ROLE_INSPECTOR},
        )
        self.assertRedirects(kept, "/manage/")
        self.admin.profile.refresh_from_db()
        self.assertEqual(self.admin.profile.role, Profile.ROLE_ADMIN)

        self.client.logout()
        self.assertContains(self.client.get("/accounts/login/"), "Forgot password?")
        link = re.search(r"https?://[^/\s]+(/accounts/reset/\S+)", mail.outbox[0].body).group(1)
        landed = self.client.get(link, follow=True)
        self.assertEqual(landed.status_code, 200)
        saved = self.client.post(
            landed.request["PATH_INFO"],
            {"new_password1": "Plantfloor1!", "new_password2": "Plantfloor1!"},
        )
        self.assertRedirects(saved, "/accounts/reset/done/")
        self.assertTrue(self.client.login(username="rita", password="Plantfloor1!"))
