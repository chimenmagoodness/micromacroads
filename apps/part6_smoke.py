"""Part 6 smoke test."""
from django.test import TestCase
from apps.accounts.models import User


class SmokeTest(TestCase):
    def test_smoke(self):
        u = User.objects.create_user(email="smoke@example.test", username="smoke", password="x")
        self.assertEqual(u.email, "smoke@example.test")
