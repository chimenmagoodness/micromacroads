from django import forms


class CampaignForm(forms.Form):
    title = forms.CharField(max_length=200)
    objective = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))
    brief = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    platforms = forms.CharField(required=False, help_text="Comma-separated, e.g. tiktok, instagram")
    total_budget = forms.DecimalField(min_value=0)
    max_capacity = forms.IntegerField(min_value=1)
    reward_per_creator = forms.DecimalField(min_value=0)
    currency = forms.CharField(max_length=3, initial="NGN")
    minimum_views = forms.IntegerField(min_value=0, initial=0)
    minimum_likes = forms.IntegerField(min_value=0, initial=0)
    minimum_comments = forms.IntegerField(min_value=0, initial=0)
    minimum_shares = forms.IntegerField(min_value=0, initial=0)
    submission_deadline = forms.DateTimeField(required=False, help_text="ISO date-time, e.g. 2026-12-31T23:59:00")
    deliverable_title = forms.CharField(max_length=200, initial="Short video")
