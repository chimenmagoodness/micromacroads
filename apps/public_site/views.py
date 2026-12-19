from django import forms
from django.shortcuts import render, redirect
from django.contrib import messages
from .models import ContactInquiry

PUBLIC_PAGES = {
"about": ("A clearer way to work together", "micromacro Ads brings creator campaigns and licensed creator content into one transparent workspace."),
"how-it-works": ("A simple path from brief to content", "Brands set a clear brief. Creators choose work that fits. Both sides can see deliverables, rights and review status."),
"brands": ("Creator campaigns, with the details up front", "Set capacity, reward, requirements and performance thresholds before inviting creators."),
"creators": ("Make great work. Keep your rights clear.", "Find paid opportunities, submit your work and understand content usage before agreeing."),
"pricing": ("Pricing built around clear scopes", "Pricing and platform fees will be published with the launch of live campaign and finance workflows. No charges apply in this demo."),
"marketplace": ("Creator content, with usage terms in view", "Explore fictional listings that show how duration, territory, platforms and usage type will be presented."),
"faq": ("Frequently asked questions", "Answers about campaign capacity, reviews, performance targets, licensing and payments."),
"help": ("How can we help?", "Find guidance for getting started. Support ticket handling will be added in a later phase."),
"terms": ("Terms of Service", "This project foundation is a product preview. These sample terms are not a binding legal agreement. Legal counsel review is required before launch."),
"privacy": ("Privacy Policy", "This project foundation stores account and contact data locally. A production privacy notice will document live data flows before launch."),
}
class ContactForm(forms.ModelForm):
    class Meta:
        model = ContactInquiry
        fields = ("name", "email", "topic", "message")
        widgets = {"message": forms.Textarea(attrs={"rows": 5})}
def home(request):
    return render(request, "public/home.html", {"featured": [("Bright Kitchen Stories", "Food · 3 short videos", "₦45,000 / creator"), ("Everyday Motion", "Wellness · 2 short videos", "12 creator places · demo")]})
def page(request, slug):
    title, intro = PUBLIC_PAGES.get(slug, ("Page not found", "This page is not available."))
    return render(request, "public/page.html", {"title": title, "intro": intro, "slug": slug, "faq": [("Are campaigns and balances live?", "No. Campaign, finance and analytics records are sample data until the next implementation phase."), ("Can brands use marketplace videos right away?", "No. Usage requires agreed rights and payment conditions. Licensing is not active in this preview."), ("How are performance targets measured?", "Campaigns can show views and likes as separate thresholds. Authorized metric collection is planned for a later phase.")]})
def contact(request):
    form = ContactForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Your inquiry was saved to this demo project. No email was sent.")
        return redirect("public:contact")
    return render(request, "public/contact.html", {"form": form})
