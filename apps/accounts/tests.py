from django.test import TestCase
from django.urls import reverse
from .models import User

class AccountFlowTests(TestCase):
    def test_django_superuser_manager_creates_internal_superuser(self):
        user = User.objects.create_superuser(email="admin@example.test", username="admin", password="Complex-pass-456!")
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.is_staff)

    def test_signup_accepts_creator_and_redirects_to_onboarding(self):
        response = self.client.post(reverse("accounts:signup"), {"email":"new@example.test", "username":"new_creator", "role":"creator", "password1":"Complex-pass-456!", "password2":"Complex-pass-456!"})
        self.assertRedirects(response, reverse("accounts:onboarding"))
        self.assertEqual(User.objects.get(email="new@example.test").role, User.Role.CREATOR)

    def test_signup_cannot_assign_staff_role(self):
        response = self.client.post(reverse("accounts:signup"), {"email":"bad@example.test", "username":"bad_user", "role":"admin", "password1":"Complex-pass-456!", "password2":"Complex-pass-456!"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(email="bad@example.test").exists())

    def test_role_redirects_to_brand_workspace(self):
        user = User.objects.create_user(email="brand@example.test", username="brand", password="Complex-pass-456!", role=User.Role.BRAND)
        self.client.force_login(user)
        response = self.client.get(reverse("accounts:redirect"))
        self.assertRedirects(response, reverse("brand:overview"))

    def test_creator_cannot_open_brand_or_platform_routes(self):
        user = User.objects.create_user(email="creator@example.test", username="creator", password="Complex-pass-456!", role=User.Role.CREATOR)
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("brand:overview")).status_code, 403)
        self.assertEqual(self.client.get(reverse("admin_dashboard:overview")).status_code, 403)

    def test_brand_profile_is_separate_from_creator_profile(self):
        from apps.brands.models import BrandProfile
        user = User.objects.create_user(email="profile@example.test", username="profile", password="Complex-pass-456!", role=User.Role.BRAND)
        profile = BrandProfile.objects.create(user=user, company_name="Sample Company")
        self.assertEqual(str(profile), "Sample Company")

    def test_creator_can_open_own_dashboard(self):
        user = User.objects.create_user(email="ok@example.test", username="ok", password="Complex-pass-456!", role=User.Role.CREATOR)
        self.client.force_login(user)
        response = self.client.get(reverse("creator:overview"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your creator workspace")

    def test_brand_and_internal_dashboard_routes_render_for_their_roles(self):
        brand = User.objects.create_user(email="brand-view@example.test", username="brand_view", password="Complex-pass-456!", role=User.Role.BRAND)
        self.client.force_login(brand)
        self.assertEqual(self.client.get(reverse("brand:overview")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin_dashboard:overview")).status_code, 403)
        staff = User.objects.create_user(email="staff@example.test", username="staff", password="Complex-pass-456!", role=User.Role.STAFF)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(reverse("admin_dashboard:overview")).status_code, 200)

    def test_creator_submission_guide_form_does_not_persist(self):
        # Part 2: real submissions are saved via the live deliverable form (action=submit_work).
        # The guide/quick form without that action must not silently create a Submission.
        from apps.submissions.models import Submission
        user = User.objects.create_user(email="submit@example.test", username="submit", password="Complex-pass-456!", role=User.Role.CREATOR)
        self.client.force_login(user)
        response = self.client.post(reverse("creator:submissions"), {"platform":"tiktok", "content_url":"https://example.test/post/1", "caption":"Sample"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Submission.objects.count(), 0)
        self.assertContains(response, "does not fetch or verify")

    def test_creator_onboarding_validates_and_creates_profile(self):
        from apps.creators.models import CreatorProfile
        user = User.objects.create_user(email="onboard@example.test", username="onboard", password="Complex-pass-456!", role=User.Role.CREATOR)
        self.client.force_login(user)
        invalid = self.client.post(reverse("accounts:onboarding"), {"name":""})
        self.assertEqual(invalid.status_code, 200)
        self.assertFalse(CreatorProfile.objects.filter(user=user).exists())
        valid = self.client.post(reverse("accounts:onboarding"), {"name":"Mina K."})
        self.assertRedirects(valid, reverse("creator:overview"))
        self.assertEqual(CreatorProfile.objects.get(user=user).display_name, "Mina K.")
