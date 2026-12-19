from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status

from apps.accounts.models import User
from apps.creators.models import CreatorProfile
from apps.social_accounts import oauth_service
from apps.social_accounts.adapters import get_adapter, list_adapters, get_capability, list_providers
from apps.social_accounts.adapters_demo import DemoAdapter
from apps.social_accounts.encryption import encrypt_token, decrypt_token
from apps.social_accounts.models import SocialAccount, OAuthState

PASSWORD = "Complex-pass-456!"


def make_creator(email="sa_creator@example.test"):
    user = User.objects.create_user(email=email, username=email.split("@")[0], password=PASSWORD, role=User.Role.CREATOR)
    return user, CreatorProfile.objects.create(user=user, display_name="SA Creator", is_public=True)


class EncryptionTests(TestCase):
    def test_round_trip(self):
        token = "sk_live_abcdef123456"
        enc = encrypt_token(token)
        self.assertNotEqual(enc, token)
        self.assertEqual(decrypt_token(enc), token)
        self.assertEqual(decrypt_token(""), "")


class AdapterRegistryTests(TestCase):
    def test_demo_adapter_registered(self):
        self.assertIn("demo", list_adapters())
        self.assertEqual(get_adapter("demo"), DemoAdapter)
        cap = get_capability("demo")
        self.assertIsNotNone(cap)
        self.assertFalse(cap.live_enabled)
        self.assertIn("Deterministic stub data", " ".join(cap.known_limitations))
        self.assertIn("demo", list_providers())


class OAuthServiceTests(TestCase):
    def setUp(self):
        self.user, self.creator = make_creator()

    def test_connect_returns_url_and_state(self):
        url, state = oauth_service.build_authorization_url(
            creator=self.creator, provider="demo", redirect_uri="https://app.example.test/callback", scopes=("profile.read",),
        )
        self.assertIn("state=", url)
        self.assertTrue(OAuthState.objects.filter(state=state, provider="demo", creator=self.creator).exists())

    def test_callback_connects_account(self):
        url, state = oauth_service.build_authorization_url(
            creator=self.creator, provider="demo", redirect_uri="https://app.example.test/callback", scopes=("profile.read",),
        )
        account = oauth_service.handle_callback(
            state=state, code="demo_code", creator=self.creator, redirect_uri="https://app.example.test/callback",
        )
        self.assertEqual(account.connection_state, SocialAccount.ConnectionState.CONNECTED)
        self.assertEqual(account.handle, "@demo_creator")
        self.assertEqual(account.platform, "demo")
        # token encrypted, not plaintext
        self.assertTrue(account.token_encrypted)
        self.assertNotEqual(account.token_encrypted, "demo_access_token")
        # state consumed
        self.assertFalse(OAuthState.objects.filter(state=state).exists())

    def test_callback_invalid_state(self):
        with self.assertRaises(Exception):
            oauth_service.handle_callback(state="nope", code="x", creator=self.creator, redirect_uri="https://app.example.test/callback")

    def test_callback_wrong_redirect_uri(self):
        url, state = oauth_service.build_authorization_url(
            creator=self.creator, provider="demo", redirect_uri="https://app.example.test/callback", scopes=(),
        )
        with self.assertRaises(Exception):
            oauth_service.handle_callback(state=state, code="demo_code", creator=self.creator, redirect_uri="https://evil.example.test/callback")

    def test_disconnect_clears_token(self):
        account = SocialAccount.objects.create(
            creator=self.creator, platform="demo", handle="@x",
            connection_state=SocialAccount.ConnectionState.CONNECTED,
            token_encrypted=encrypt_token("tok"), refresh_token_encrypted=encrypt_token("rt"),
        )
        oauth_service.revoke_and_disconnect(social_account=account, actor=self.user)
        account.refresh_from_db()
        self.assertEqual(account.connection_state, SocialAccount.ConnectionState.DISCONNECTED)
        self.assertEqual(account.token_encrypted, "")
        self.assertEqual(account.refresh_token_encrypted, "")
        self.assertIsNotNone(account.disconnected_at)


class SocialAccountAPIViewSetTests(TestCase):
    def setUp(self):
        self.user, self.creator = make_creator()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_list_excludes_tokens(self):
        SocialAccount.objects.create(
            creator=self.creator, platform="demo", handle="@api",
            connection_state=SocialAccount.ConnectionState.CONNECTED,
            token_encrypted=encrypt_token("secret_token"),
        )
        resp = self.client.get(reverse("api_v1:social-accounts-list"))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertNotIn("token_encrypted", data["results"][0])
        self.assertNotIn("refresh_token_encrypted", data["results"][0])

    def test_connect_endpoint(self):
        resp = self.client.post(reverse("api_v1:social-accounts-connect"), {
            "provider": "demo", "redirect_uri": "https://app.example.test/callback", "scopes": ["profile.read"],
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        body = resp.json()
        self.assertIn("authorization_url", body)
        self.assertIn("state", body)
