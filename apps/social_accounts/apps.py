from django.apps import AppConfig


class SocialAccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.social_accounts'

    def ready(self):  # noqa: D401
        # Import demo adapter so the capability/adapter registry is populated.
        import apps.social_accounts.adapters_demo  # noqa: F401
