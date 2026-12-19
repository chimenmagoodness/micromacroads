# Seed default platform fee rules (illustrative, NGN). Admins can adjust via the
# finance workspace. These are NOT legal or tax advice; configure per jurisdiction.

from decimal import Decimal
from django.db import migrations


def seed_fee_rules(apps, schema_editor):
    PlatformFeeRule = apps.get_model("payments", "PlatformFeeRule")
    defaults = [
        ("platform_fee", Decimal("0.05"), "Platform service fee on creator rewards (5%)."),
        ("processing_fee", Decimal("0.015"), "Estimated payment processing fee (1.5%)."),
        ("tax", Decimal("0.075"), "Estimated tax / VAT (7.5%)."),
    ]
    for fee_type, rate, description in defaults:
        PlatformFeeRule.objects.get_or_create(
            fee_type=fee_type, currency="NGN", is_active=True, version=1,
            defaults={"rate": rate, "campaign_type": "", "min_amount": Decimal("0"),
                      "max_amount": None, "effective_to": None,
                      "description": description},
        )


def unseed_fee_rules(apps, schema_editor):
    PlatformFeeRule = apps.get_model("payments", "PlatformFeeRule")
    PlatformFeeRule.objects.filter(currency="NGN", version=1).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0004_paymenttransaction_campaign_feecalculationsnapshot_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_fee_rules, unseed_fee_rules),
    ]
