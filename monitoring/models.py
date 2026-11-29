from django.conf import settings
from django.db import models


class ActiveQuerySet(models.QuerySet):
    def active(self):
        return self.filter(archived_at__isnull=True)


class Profile(models.Model):
    ROLE_INSPECTOR = "inspector"
    ROLE_SUPERVISOR = "supervisor"
    ROLE_ADMIN = "admin"
    ROLE_CHOICES = [
        (ROLE_INSPECTOR, "Inspector"),
        (ROLE_SUPERVISOR, "Supervisor"),
        (ROLE_ADMIN, "Admin"),
    ]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_INSPECTOR)
    sites = models.ManyToManyField("Site", blank=True, related_name="staff")

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()})"


class Site(models.Model):
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    archived_at = models.DateTimeField(null=True, blank=True)

    objects = ActiveQuerySet.as_manager()

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Equipment(models.Model):
    STATUS_OPERATIONAL = "operational"
    STATUS_WARNING = "warning"
    STATUS_CRITICAL = "critical"
    STATUS_OFFLINE = "offline"
    STATUS_CHOICES = [
        (STATUS_OPERATIONAL, "Operational"),
        (STATUS_WARNING, "Warning"),
        (STATUS_CRITICAL, "Critical"),
        (STATUS_OFFLINE, "Offline"),
    ]
    FREQUENCY_DAILY = "daily"
    FREQUENCY_WEEKLY = "weekly"
    FREQUENCY_MONTHLY = "monthly"
    FREQUENCY_CHOICES = [
        (FREQUENCY_DAILY, "Daily"),
        (FREQUENCY_WEEKLY, "Weekly"),
        (FREQUENCY_MONTHLY, "Monthly"),
    ]

    site = models.ForeignKey(Site, related_name="equipment", on_delete=models.CASCADE)
    template = models.ForeignKey(
        "ChecklistTemplate",
        related_name="equipment",
        on_delete=models.PROTECT,
    )
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=40, unique=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPERATIONAL)
    frequency = models.CharField(max_length=16, choices=FREQUENCY_CHOICES, default=FREQUENCY_WEEKLY)
    last_inspected_at = models.DateTimeField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)

    objects = ActiveQuerySet.as_manager()

    class Meta:
        ordering = ["site__name", "name"]
        verbose_name_plural = "equipment"

    def __str__(self):
        return f"{self.code} · {self.name}"


class ChecklistTemplate(models.Model):
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.name


class ChecklistItem(models.Model):
    template = models.ForeignKey(
        ChecklistTemplate, related_name="items", on_delete=models.CASCADE
    )
    text = models.CharField(max_length=255)
    is_critical = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=0)
    archived_at = models.DateTimeField(null=True, blank=True)

    objects = ActiveQuerySet.as_manager()

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return self.text


class Inspection(models.Model):
    RESULT_PASS = "pass"
    RESULT_FAIL = "fail"
    RESULT_CHOICES = [
        (RESULT_PASS, "Pass"),
        (RESULT_FAIL, "Fail"),
    ]

    equipment = models.ForeignKey(Equipment, related_name="inspections", on_delete=models.CASCADE)
    inspector = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="inspections", on_delete=models.PROTECT
    )
    template = models.ForeignKey(ChecklistTemplate, on_delete=models.PROTECT)
    submitted_at = models.DateTimeField(auto_now_add=True)
    overall_result = models.CharField(max_length=10, choices=RESULT_CHOICES)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-submitted_at"]

    def __str__(self):
        return f"{self.equipment.code} · {self.get_overall_result_display()}"


class InspectionResult(models.Model):
    RESULT_PASS = "pass"
    RESULT_FAIL = "fail"
    RESULT_NA = "na"
    RESULT_CHOICES = [
        (RESULT_PASS, "Pass"),
        (RESULT_FAIL, "Fail"),
        (RESULT_NA, "N/A"),
    ]

    inspection = models.ForeignKey(Inspection, related_name="results", on_delete=models.CASCADE)
    item = models.ForeignKey(ChecklistItem, on_delete=models.PROTECT)
    result = models.CharField(max_length=10, choices=RESULT_CHOICES)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["item__order", "id"]

    def __str__(self):
        return f"{self.item.text}: {self.get_result_display()}"


class InspectionPhoto(models.Model):
    inspection = models.ForeignKey(Inspection, related_name="photos", on_delete=models.CASCADE)
    image = models.ImageField(upload_to="inspections/%Y/%m/")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Photo for inspection {self.inspection_id}"


class AlertQuerySet(models.QuerySet):
    def unresolved(self):
        return self.filter(resolved_at__isnull=True)


class Alert(models.Model):
    SEVERITY_WARNING = "warning"
    SEVERITY_CRITICAL = "critical"
    SEVERITY_CHOICES = [
        (SEVERITY_WARNING, "Warning"),
        (SEVERITY_CRITICAL, "Critical"),
    ]

    equipment = models.ForeignKey(Equipment, related_name="alerts", on_delete=models.CASCADE)
    inspection = models.ForeignKey(
        Inspection, related_name="alerts", null=True, blank=True, on_delete=models.SET_NULL
    )
    message = models.CharField(max_length=255)
    severity = models.CharField(max_length=20, choices=SEVERITY_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="acknowledged_alerts",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="resolved_alerts",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    resolved_inspection = models.ForeignKey(
        Inspection,
        related_name="resolutions",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )

    objects = AlertQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.message

    @property
    def is_open(self):
        return self.resolved_at is None


class CorrectiveAction(models.Model):
    alert = models.OneToOneField(Alert, related_name="action", on_delete=models.CASCADE)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="assigned_actions", on_delete=models.PROTECT
    )
    due_on = models.DateField()
    fix_note = models.TextField(blank=True)
    photo = models.ImageField(upload_to="corrective/%Y/%m/", blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="closed_actions",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )

    def __str__(self):
        return f"Fix for {self.alert_id} due {self.due_on}"


class PushSubscription(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="push_subscriptions", on_delete=models.CASCADE
    )
    endpoint = models.TextField(unique=True)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Push for {self.user_id}"
