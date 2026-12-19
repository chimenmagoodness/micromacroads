from django.test import TestCase
from django.urls import reverse
from .models import ContactInquiry

class PublicPageTests(TestCase):
    def test_home_and_marketing_pages_render(self):
        for name in ("home", "about", "how_it_works", "brands", "creators", "pricing", "marketplace", "faq", "help", "terms", "privacy"):
            response = self.client.get(reverse(f"public:{name}"))
            self.assertEqual(response.status_code, 200, name)

    def test_contact_form_saves_inquiry_without_claiming_email_delivery(self):
        response = self.client.post(reverse("public:contact"), {"name":"Casey", "email":"casey@example.test", "topic":"brand", "message":"Interested in a campaign."})
        self.assertRedirects(response, reverse("public:contact"))
        self.assertEqual(ContactInquiry.objects.count(), 1)
        self.assertContains(self.client.get(reverse("public:contact")), "This demo saves your inquiry locally")

    def test_auth_pages_render(self):
        for name in ("signup", "login", "password_reset"):
            self.assertEqual(self.client.get(reverse(f"accounts:{name}")).status_code, 200, name)
