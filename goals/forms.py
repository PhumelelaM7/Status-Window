from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

from .models import Goal
from .proof import ProofImageError, validate_proof_image


class GoalForm(forms.ModelForm):
    """Form for creating or editing a Goal."""

    class Meta:
        model = Goal

        # Added end_date so the user can set an optional deadline
        # when creating or editing a goal. is_major marks goals that
        # need proof when reporting completion to Mitoshi.
        fields = [
            "title",
            "why_it_matters",
            "success_definition",
            "term",
            "end_date",
            "is_major",
        ]

        widgets = {
            "term": forms.Select(),
            "why_it_matters": forms.Textarea(attrs={"rows": 3}),
            "success_definition": forms.Textarea(attrs={"rows": 3}),
            # A proper date picker, same technique as the reschedule
            # form's date input
            "end_date": forms.DateInput(attrs={"type": "date"}),
        }

        labels = {
            "is_major": "Major goal (proof required to complete)",
        }


class GoalCompletionReportForm(forms.Form):
    """Report to Mitoshi: what the hunter achieved, plus optional proof."""

    text = forms.CharField(
        min_length=40,
        max_length=1500,
        label="What did you achieve? Be specific.",
        widget=forms.Textarea(
            attrs={
                "rows": 6,
                "minlength": 40,
                "maxlength": 1500,
                "placeholder": "Name the work, the result, and how you know it is done.",
            }
        ),
        error_messages={
            "min_length": "Be specific. The report needs at least 40 characters.",
            "max_length": "Keep the report to 1500 characters.",
            "required": "What did you achieve? Be specific.",
        },
    )
    proof_image = forms.FileField(
        required=False,
        label="Proof image (JPEG, PNG, or WebP, max 3 MB)",
        widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
    )
    proof_url = forms.URLField(
        required=False,
        label="Proof URL (optional)",
        assume_scheme="https",
    )
    honesty = forms.BooleanField(
        required=False,
        label="I did not fully finish this goal",
    )

    def clean_proof_image(self):
        """Validate the upload from file content, not from its name."""

        uploaded = self.cleaned_data.get("proof_image")
        if not uploaded:
            return uploaded
        try:
            validate_proof_image(uploaded)
        except ProofImageError as exc:
            raise ValidationError(str(exc)) from exc
        return uploaded

    def clean_proof_url(self):
        """Accept only http(s) URLs."""

        url = (self.cleaned_data.get("proof_url") or "").strip()
        if not url:
            return ""
        validator = URLValidator(schemes=["http", "https"])
        try:
            validator(url)
        except ValidationError as exc:
            raise ValidationError("Enter a valid http or https URL.") from exc
        return url

    def proof_present(self):
        """True when the hunter attached an image, a URL, or both."""

        if not self.is_valid():
            return False
        return bool(self.cleaned_data.get("proof_image") or self.cleaned_data.get("proof_url"))