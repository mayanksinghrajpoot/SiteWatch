from django import forms
from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.models import User
from django.contrib.auth.validators import UnicodeUsernameValidator

from .models import ChecklistItem, ChecklistTemplate, Equipment, Profile, Site


class StyledModelForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxInput):
                continue
            css = field.widget.attrs.get("class", "")
            field.widget.attrs["class"] = f"{css} field".strip()


class SiteForm(StyledModelForm):
    class Meta:
        model = Site
        fields = ["name", "address"]


class EquipmentForm(StyledModelForm):
    class Meta:
        model = Equipment
        fields = ["site", "name", "code", "status", "frequency", "template"]


class ChecklistTemplateForm(StyledModelForm):
    class Meta:
        model = ChecklistTemplate
        fields = ["name", "description"]


class SiteAccessForm(forms.Form):
    user = forms.ModelChoiceField(queryset=User.objects.order_by("username"))
    sites = forms.ModelMultipleChoiceField(
        queryset=Site.objects.order_by("name"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].widget.attrs["class"] = "field"
        self.fields["user"].label_from_instance = lambda user: (
            f"{user.username} ({user.profile.get_role_display()})"
            if hasattr(user, "profile")
            else user.username
        )


class SitewatchPasswordResetForm(PasswordResetForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].widget.attrs["class"] = "field"

    def get_users(self, email):
        matches = User.objects.filter(email__iexact=email, is_active=True)
        return (user for user in matches if user.email.lower() == email.lower())


class InviteForm(forms.Form):
    username = forms.CharField(max_length=150, validators=[UnicodeUsernameValidator()])
    email = forms.EmailField()
    first_name = forms.CharField(max_length=150, required=False)
    role = forms.ChoiceField(choices=Profile.ROLE_CHOICES)
    sites = forms.ModelMultipleChoiceField(
        queryset=Site.objects.order_by("name"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("username", "email", "first_name", "role"):
            self.fields[name].widget.attrs["class"] = "field"

    def clean_username(self):
        username = self.cleaned_data["username"]
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("That username is already in use.")
        return username

    def clean_email(self):
        email = self.cleaned_data["email"]
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("That email is already in use.")
        return email


class AssignActionForm(forms.Form):
    assignee = forms.ModelChoiceField(queryset=User.objects.filter(is_active=True).order_by("username"))
    due_on = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assignee"].widget.attrs["class"] = "field"
        self.fields["due_on"].widget.attrs["class"] = "field"
        self.fields["assignee"].label_from_instance = lambda user: (
            user.get_full_name() or user.username
        )


class ChecklistItemForm(StyledModelForm):
    class Meta:
        model = ChecklistItem
        fields = ["template", "text", "is_critical"]
        labels = {"is_critical": "Failing this item is critical"}
