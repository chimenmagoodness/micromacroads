from django import forms
from apps.creators.models import CreatorProfile
from apps.social_accounts.models import SocialAccount


class SubmissionPreviewForm(forms.Form):
    platform = forms.ChoiceField(choices=[("tiktok", "TikTok"), ("instagram", "Instagram"), ("youtube", "YouTube Shorts"), ("other", "Other")])
    content_url = forms.URLField(label="Published content URL", help_text="Use a public post URL. This saves a submission record; it does not fetch or verify the post.")
    caption = forms.CharField(max_length=500, required=False, widget=forms.Textarea(attrs={"rows": 3}))


class CreatorProfileForm(forms.ModelForm):
    class Meta:
        model = CreatorProfile
        fields = ["display_name", "niche", "bio", "country", "city", "profile_image", "is_public"]


class SocialAccountForm(forms.ModelForm):
    class Meta:
        model = SocialAccount
        fields = ["platform", "handle", "profile_url"]


class ListingForm(forms.Form):
    title = forms.CharField(max_length=200)
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    published_url = forms.URLField(required=False)
    category = forms.CharField(max_length=80, required=False)
    asking_price = forms.DecimalField(min_value=0)
    currency = forms.CharField(max_length=3, initial="NGN")
    rights_declaration = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), help_text="Confirm you hold rights to license this content. A declaration is required for review but is not definitive legal proof.")
    submit_for_review = forms.BooleanField(required=False)
