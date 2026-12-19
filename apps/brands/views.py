from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from django.utils import timezone
from apps.accounts.models import User
from apps.audit.models import AuditEvent
from apps.brands.forms import CampaignForm
from apps.brands.models import BrandMembership, BrandProfile
from apps.brands.permissions import accessible_brands
from apps.brands.services import ensure_owner_membership, invite_member
from apps.brands import services as brand_services
from apps.campaigns.models import Campaign
from apps.campaigns import services as campaign_services
from apps.content_marketplace.models import ContentListing
from apps.creators.models import CreatorProfile
from apps.crm.models import Lead
from apps.crm import services as crm_services
from apps.deliverables.models import Deliverable
from apps.invoices.models import Invoice
from apps.invoices import services as invoice_services
from apps.licensing.models import LicensingRequest
from apps.licensing import services as licensing_services
from apps.messaging.models import Conversation
from apps.messaging import services as messaging_services
from apps.notifications.models import Notification
from apps.proposals.models import Proposal
from apps.proposals import services as proposal_services
from apps.reservations.models import Reservation
from apps.reservations import services as reservation_services
from apps.submissions.models import Submission
from apps.submissions import services as submission_services
from .pages import ADMIN_DATA, DEMO_ROWS, PAGE_DATA


def _err(request, exc):
    msgs = exc.messages if hasattr(exc, "messages") else [str(exc)]
    messages.error(request, "; ".join(msgs))


def _brand(user):
    b = accessible_brands(user).first()
    if not b:
        b = BrandProfile.objects.filter(user=user).first()
        if b:
            ensure_owner_membership(b, user)
    return b


def _csv(v):
    return [x.strip() for x in (v or "").split(",") if x.strip()]


def _dt(v):
    if not v:
        return None
    from django.utils.dateparse import parse_datetime
    dt = parse_datetime(v)
    if dt is None:
        from django.utils.dateparse import parse_date
        d = parse_date(v)
        if d:
            return timezone.make_aware(timezone.datetime(d.year, d.month, d.day, 23, 59))
        raise ValidationError("Invalid date-time format. Use e.g. 2026-12-31T23:59:00")
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return dt


@login_required
def dashboard(request, page="overview"):
    if request.user.role != User.Role.BRAND:
        raise PermissionDenied
    if request.user.suspended_at or not request.user.is_active:
        raise PermissionDenied("This account is suspended.")
    page = page if page in PAGE_DATA else "overview"
    brand = _brand(request.user)
    ctx = {"page_key": page, "area": "brand", "brand": brand}

    if request.method == "POST":
        action = request.POST.get("action", "")
        try:
            if action == "create_campaign" and brand:
                form = CampaignForm(request.POST)
                if not form.is_valid():
                    messages.error(request, "Please correct the campaign form.")
                    ctx["campaign_form"] = form
                else:
                    d = form.cleaned_data
                    campaign_services.create_campaign(
                        brand=brand, actor=request.user, title=d["title"], objective=d["objective"], brief=d["brief"],
                        platforms=_csv(d["platforms"]), total_budget=d["total_budget"], max_capacity=d["max_capacity"],
                        reward_per_creator=d["reward_per_creator"], currency=d["currency"].upper(),
                        minimum_views=d["minimum_views"], minimum_likes=d["minimum_likes"],
                        minimum_comments=d["minimum_comments"], minimum_shares=d["minimum_shares"],
                        submission_deadline=_dt(request.POST.get("submission_deadline")),
                        required_deliverables=[{"title": d["deliverable_title"], "type": "video", "platform": (_csv(d["platforms"])[0] if _csv(d["platforms"]) else "")}],
                    )
                    messages.success(request, "Campaign draft saved. Submit it for platform review, then a staff member publishes it.")
                    return redirect("brand:campaigns")
            elif action == "campaign_action" and brand:
                campaign = Campaign.objects.get(pk=request.POST["campaign_id"], brand=brand)
                verb = request.POST.get("verb", "")
                fn = {"submit": campaign_services.submit_for_review, "publish": campaign_services.publish_campaign, "pause": campaign_services.pause_campaign, "resume": campaign_services.resume_campaign, "complete": campaign_services.complete_campaign, "archive": campaign_services.archive_campaign, "cancel": campaign_services.cancel_campaign}.get(verb)
                if not fn:
                    raise ValidationError("Unknown campaign action.")
                fn(campaign=campaign, actor=request.user)
                messages.success(request, f"Campaign {verb} recorded.")
                return redirect("brand:campaigns")
            elif action == "approve_reservation":
                r = Reservation.objects.get(pk=request.POST["reservation_id"])
                reservation_services.approve_reservation(reservation=r, actor=request.user)
                messages.success(request, "Reservation approved; the place is now permanently occupied.")
                return redirect("brand:campaigns")
            elif action == "reject_reservation":
                r = Reservation.objects.get(pk=request.POST["reservation_id"])
                reservation_services.reject_reservation(reservation=r, actor=request.user, reason=request.POST.get("reason", ""))
                messages.success(request, "Reservation rejected; temporary capacity released.")
                return redirect("brand:campaigns")
            elif action == "review_submission":
                s = Submission.objects.get(pk=request.POST["submission_id"])
                submission_services.review_submission(submission=s, actor=request.user, decision=request.POST.get("decision", ""), reason=request.POST.get("reason", ""), feedback=request.POST.get("feedback", ""))
                messages.success(request, "Review decision recorded and preserved in history.")
                return redirect("brand:deliverables")
            elif action == "create_lead" and brand:
                crm_services.create_lead(brand=brand, actor=request.user, lead_data={"company_name": request.POST.get("company_name", ""), "website": request.POST.get("website", ""), "industry": request.POST.get("industry", ""), "lead_source": request.POST.get("lead_source", ""), "estimated_value": Decimal(request.POST.get("estimated_value") or "0"), "currency": (request.POST.get("currency") or "NGN").upper(), "notes": request.POST.get("notes", ""), "follow_up_date": _dt(request.POST.get("follow_up_date"))}, contact_data={"name": request.POST.get("contact_name", ""), "email": request.POST.get("contact_email", ""), "phone": request.POST.get("contact_phone", "")} if request.POST.get("contact_name") else None)
                messages.success(request, "Lead created.")
                return redirect("brand:crm")
            elif action == "lead_stage" and brand:
                lead = Lead.objects.get(pk=request.POST["lead_id"], brand=brand)
                crm_services.change_stage(lead=lead, actor=request.user, new_status=request.POST.get("status", ""))
                messages.success(request, "Pipeline stage updated.")
                return redirect("brand:crm")
            elif action == "create_proposal" and brand:
                lead = Lead.objects.filter(pk=request.POST.get("lead_id"), brand=brand).first() if request.POST.get("lead_id") else None
                proposal_services.create_proposal(brand=brand, actor=request.user, proposal_data={"title": request.POST.get("title", ""), "objectives": request.POST.get("objectives", ""), "strategy": request.POST.get("strategy", ""), "creator_quantity": int(request.POST.get("creator_quantity") or 1), "deliverables_summary": request.POST.get("deliverables_summary", ""), "platforms": _csv(request.POST.get("platforms", "")), "currency": (request.POST.get("currency") or "NGN").upper(), "valid_until": _dt(request.POST.get("valid_until")), "lead": lead}, line_items=[{"description": request.POST.get("line_description") or "Program", "quantity": Decimal("1"), "unit_price": Decimal(request.POST.get("line_amount") or "0")}])
                messages.success(request, "Proposal draft created.")
                return redirect("brand:proposals")
            elif action == "proposal_action" and brand:
                p = Proposal.objects.get(pk=request.POST["proposal_id"], brand=brand)
                verb = request.POST.get("verb", "")
                if verb == "send":
                    proposal_services.send_proposal(proposal=p, actor=request.user)
                elif verb == "accept":
                    proposal_services.accept_proposal(proposal=p, actor=request.user)
                    messages.success(request, "Proposal accepted and converted to a campaign DRAFT (not published). Review funding/readiness before publishing.")
                    return redirect("brand:campaigns")
                elif verb == "decline":
                    proposal_services.decline_proposal(proposal=p, actor=request.user)
                messages.success(request, f"Proposal {verb} recorded.")
                return redirect("brand:proposals")
            elif action == "create_invoice" and brand:
                lead = Lead.objects.filter(pk=request.POST.get("lead_id"), brand=brand).first() if request.POST.get("lead_id") else None
                invoice_services.create_invoice(brand=brand, actor=request.user, invoice_data={"client_name": request.POST.get("client_name", ""), "currency": (request.POST.get("currency") or "NGN").upper(), "due_date": (request.POST.get("due_date") or None), "lead": lead, "notes": request.POST.get("notes", "")}, line_items=[{"description": request.POST.get("line_description") or "Services", "quantity": Decimal("1"), "unit_price": Decimal(request.POST.get("line_amount") or "0")}])
                messages.success(request, "Invoice draft created.")
                return redirect("brand:invoices")
            elif action == "issue_invoice" and brand:
                inv = Invoice.objects.get(pk=request.POST["invoice_id"], brand=brand)
                invoice_services.issue_invoice(invoice=inv, actor=request.user)
                messages.success(request, "Invoice issued.")
                return redirect("brand:invoices")
            elif action == "manual_payment" and brand:
                inv = Invoice.objects.get(pk=request.POST["invoice_id"], brand=brand)
                invoice_services.record_manual_payment(invoice=inv, actor=request.user, amount=request.POST.get("amount"), reference=request.POST.get("reference", ""), note=request.POST.get("note", ""))
                messages.success(request, "Manual payment recorded (not provider-confirmed).")
                return redirect("brand:invoices")
            elif action == "create_license_request" and brand:
                listing = ContentListing.objects.get(pk=request.POST["listing_id"])
                licensing_services.create_request(listing=listing, brand=brand, actor=request.user, usage_type=request.POST.get("usage_type", "organic_reposting"), platforms=_csv(request.POST.get("platforms", "")), territory=request.POST.get("territory", ""), duration_days=int(request.POST.get("duration_days") or 30), proposed_price=Decimal(request.POST.get("proposed_price") or "0"), currency=(request.POST.get("currency") or "NGN").upper(), paid_advertising_permission=bool(request.POST.get("paid_advertising_permission")), organic_reposting_permission=bool(request.POST.get("organic_reposting_permission")))
                messages.success(request, "Licensing request sent.")
                return redirect("brand:licensing")
            elif action == "license_offer" and brand:
                req = LicensingRequest.objects.get(pk=request.POST["request_id"], brand=brand)
                licensing_services.make_offer(request_obj=req, actor=request.user, proposed_price=Decimal(request.POST.get("proposed_price") or "0"), message=request.POST.get("message", ""))
                messages.success(request, "Offer recorded.")
                return redirect("brand:licensing")
            elif action == "license_accept" and brand:
                req = LicensingRequest.objects.get(pk=request.POST["request_id"], brand=brand)
                licensing_services.accept_request(request_obj=req, actor=request.user)
                messages.info(request, "License agreement snapshot recorded. Payment is NOT confirmed and commercial use still requires payment conditions to be met.")
                return redirect("brand:licensing")
            elif action == "invite_member" and brand:
                invite_member(brand=brand, actor=request.user, email=request.POST.get("email", ""), role=request.POST.get("role", "member"))
                messages.success(request, "Invitation created (token is delivered out-of-band in this phase; check logs/server for the link in development).")
                return redirect("brand:team")
            elif action == "update_brand" and brand:
                brand.company_name = request.POST.get("company_name", brand.company_name)
                brand.website = request.POST.get("website", "")
                brand.industry = request.POST.get("industry", "")
                brand.country = request.POST.get("country", "")
                brand.billing_email = request.POST.get("billing_email", "")
                brand.save()
                messages.success(request, "Brand settings updated.")
                return redirect("brand:settings")
            elif action == "mark_notification_read":
                Notification.objects.filter(pk=request.POST["notification_id"], recipient=request.user).update(is_read=True)
                return redirect("brand:notifications")
            elif action == "send_message":
                conv = Conversation.objects.get(pk=request.POST["conversation_id"])
                messaging_services.send_message(conversation=conv, actor=request.user, body=request.POST.get("body", ""))
                return redirect("brand:messages")
            elif action == "create_conversation":
                other = User.objects.get(pk=request.POST["other_user_id"])
                messaging_services.get_or_create_conversation(users=[other], actor=request.user, subject=request.POST.get("subject", ""))
                return redirect("brand:messages")
        except (ValidationError, PermissionDenied, ValueError, KeyError) as exc:
            _err(request, exc)
            return redirect(request.path)

    page_data = dict(PAGE_DATA[page])
    demo_rows = DEMO_ROWS.get(page, [])
    ctx["campaign_form"] = ctx.get("campaign_form") or CampaignForm()

    if brand:
        if page == "campaigns" or page == "overview":
            camps = Campaign.objects.filter(brand=brand).select_related("brand")[:25]
            ctx["campaigns"] = camps
            ctx["capacity_map"] = {c.pk: reservation_services.capacity_info(c) for c in camps}
            ctx["reservations"] = Reservation.objects.filter(campaign__brand=brand).select_related("campaign", "creator")[:25]
            demo_rows = [[c.title, c.status, f"{reservation_services.capacity_info(c)['used']}/{c.max_capacity} places used", f"{c.currency} {c.reward_per_creator}/creator", c.terms_version_label] for c in camps]
            page_data["note"] = "Live campaigns for your organization."
        elif page == "deliverables":
            subs = Submission.objects.filter(campaign__brand=brand).select_related("campaign", "creator", "deliverable")[:25]
            ctx["submissions"] = subs
            ctx["deliverables"] = Deliverable.objects.filter(campaign__brand=brand)[:25]
            demo_rows = [[s.campaign.title, s.creator.display_name, s.deliverable.title, s.status, s.feedback or s.rejection_reason or "Awaiting review"] for s in subs]
            page_data["note"] = "Live review queue for your organization. Rejections require a reason; history is preserved."
        elif page == "crm":
            leads = Lead.objects.filter(brand=brand)[:25]
            ctx["leads"] = leads
            demo_rows = [[l.company_name, l.status, f"{l.currency} {l.estimated_value}", str(l.follow_up_date or ""), "Client" if l.is_client else "Lead"] for l in leads]
            page_data["note"] = "Live CRM scoped to your organization. Converting a won lead marks it as a client without duplicating records."
        elif page == "proposals":
            props = Proposal.objects.filter(brand=brand)[:25]
            ctx["proposals"] = props
            ctx["leads"] = Lead.objects.filter(brand=brand)[:25]
            demo_rows = [[p.title, p.status, f"{p.currency} {p.total}", str(p.valid_until or ""), "Live proposal"] for p in props]
            page_data["note"] = "Live proposals. Acceptance creates a campaign DRAFT only — never auto-publishes."
        elif page == "invoices" or page == "reminders":
            invs = Invoice.objects.filter(brand=brand)[:25]
            ctx["invoices"] = invs
            ctx["leads"] = Lead.objects.filter(brand=brand)[:25]
            demo_rows = [[i.invoice_number, i.client_name, f"{i.currency} {i.outstanding_balance} outstanding", str(i.due_date or ""), i.status] for i in invs]
            page_data["note"] = "Live invoices. Manual payments are recorded as manual only — never provider-confirmed. Revenue is not collected cash until confirmed."
        elif page == "marketplace":
            listings = ContentListing.objects.filter(status=ContentListing.Status.PUBLISHED, is_available=True)[:25]
            ctx["published_listings"] = listings
            demo_rows = [[l.title, l.creator.display_name, f"{l.currency} {l.asking_price}", l.category, "Live listing"] for l in listings]
            page_data["note"] = "Published marketplace listings. Protected content is not downloadable merely because a request exists."
        elif page == "licensing":
            reqs = LicensingRequest.objects.filter(brand=brand)[:25]
            ctx["licensing_requests"] = reqs
            ctx["published_listings"] = ContentListing.objects.filter(status=ContentListing.Status.PUBLISHED, is_available=True)[:25]
            demo_rows = [[str(r.pk)[:8], r.usage_type, f"{r.currency} {r.proposed_price}", r.status, "Payment confirmed" if r.payment_confirmed else "Payment NOT confirmed"] for r in reqs]
            page_data["note"] = "Live licensing negotiations. Accepted terms become an immutable agreement snapshot; payment remains unconfirmed until a verified provider webhook confirms payment."
        elif page == "payouts" or page == "wallet":
            from apps.payments.models import Payout
            from apps.wallet.models import Wallet
            payouts = Payout.objects.filter(creator__user=request.user)[:25] if request.user.role == User.Role.CREATOR else Payout.objects.none()
            wallet = Wallet.objects.filter(creator__user=request.user).first() if request.user.role == User.Role.CREATOR else None
            ctx["payouts"] = payouts
            ctx["wallet"] = wallet
            demo_rows = [[str(p.pk)[:8], f"{p.currency} {p.amount}", p.status, str(p.provider_reference or ""), "Provider reference shown only when paid"] for p in payouts]
            page_data["note"] = "Live payouts. Wallet credited only from confirmed escrow/payout events."
        elif page == "creators":
            creators = CreatorProfile.objects.filter(is_public=True)[:25]
            ctx["public_creators"] = creators
            demo_rows = [[c.display_name, c.country, ", ".join(c.platforms or []), c.niche, "Public profile"] for c in creators]
            page_data["note"] = "Live public creator profiles."
        elif page == "analytics":
            from apps.analytics.services import campaign_performance
            camps = Campaign.objects.filter(brand=brand)[:25]
            ctx["campaigns"] = camps
            demo_rows = []
            for c in camps:
                perf = campaign_performance(c)
                demo_rows.append([c.title, f"{perf['views']} views", f"{perf['likes']} likes", f"{perf['qualified']}/{perf['participants']} qualified", "Latest-snapshot totals"])
            page_data["note"] = "Live campaign performance from latest metric snapshots (provenance per snapshot)."
        elif page == "team":
            members = BrandMembership.objects.filter(brand=brand).select_related("user")
            ctx["members"] = members
            demo_rows = [[m.user.email, m.role, m.status, str(m.joined_at.date()), "Live member"] for m in members]
            page_data["note"] = "Live team. Only members of this organization can access its data."
        elif page == "messages":
            convs = Conversation.objects.filter(participants__user=request.user).distinct()[:25]
            ctx["conversations"] = convs
            ctx["all_users"] = User.objects.exclude(pk=request.user.pk).filter(is_active=True)[:25]
            demo_rows = [[c.subject or "Conversation", str(c.last_message_at), "", "", "Live conversation"] for c in convs]
            page_data["note"] = "Live conversations — only participants can read or send."
        elif page == "notifications":
            notifs = Notification.objects.filter(recipient=request.user)[:25]
            ctx["notifications_list"] = notifs
            demo_rows = [[n.title, n.body[:80], n.notification_type, "Read" if n.is_read else "Unread", str(n.created_at.date())] for n in notifs]
            page_data["note"] = "Your live notifications."

    ctx["page"] = page_data
    ctx["demo_rows"] = demo_rows
    return render(request, "brand/page.html", ctx)


@login_required
def admin_dashboard(request, page="overview"):
    if not (request.user.is_superuser or request.user.role in (User.Role.ADMIN, User.Role.STAFF)):
        raise PermissionDenied
    page = page if page in ADMIN_DATA else "overview"
    page_data = dict(ADMIN_DATA[page])
    demo_rows = DEMO_ROWS.get("campaigns") or []
    if page == "audit":
        events = AuditEvent.objects.filter()[:25]
        demo_rows = [[e.action, e.target_type, e.target_id, str(e.created_at), str(e.actor_id or "system")] for e in events]
        page_data["note"] = "Live audit log (sensitive actions). No secrets are logged."
    elif page == "users":
        users = User.objects.all()[:25]
        demo_rows = [[u.email, u.role, "Suspended" if u.suspended_at else "Active", "Verified" if u.email_verified else "Unverified", str(u.date_joined.date())] for u in users]
        page_data["note"] = "Live users. Role changes are server-controlled and audited via /api/v1/ services."
    elif page == "campaigns":
        camps = Campaign.objects.all()[:25]
        demo_rows = [[c.title, c.brand.company_name, c.status, f"{reservation_services.capacity_info(c)['used']}/{c.max_capacity}", c.terms_version_label] for c in camps]
        page_data["note"] = "Live campaigns. Publish actions require staff/admin and readiness checks."
    elif page == "reservations":
        res = Reservation.objects.all()[:25]
        demo_rows = [[str(r.pk)[:8], r.campaign.title, r.creator.display_name, r.status, str(r.expires_at or "")] for r in res]
        page_data["note"] = "Live reservations and capacity state."
    elif page == "verification":
        from apps.verification.models import ContentVerification, SocialVerificationRequest
        verifs = ContentVerification.objects.all()[:25]
        rows_cv = [[str(v.pk)[:8], v.campaign.title, v.creator.display_name, v.status, f"AI: {v.ai_status}"] for v in verifs]
        reqs = SocialVerificationRequest.objects.all()[:25]
        rows_sv = [[str(r.pk)[:8], r.creator.display_name, r.status, r.method, str(r.created_at.date())] for r in reqs]
        demo_rows = rows_cv + rows_sv
        page_data["note"] = "Live content verifications (local checks formula-based; AI only when configured) and social verification requests."
    elif page == "risk":
        from apps.fraud_detection.models import FraudAssessment
        assessments = FraudAssessment.objects.all()[:25]
        demo_rows = [[f"{a.level.upper()} {a.score}", a.subject_type, str(a.subject_id)[:8], ", ".join(s.signal_type for s in a.signals.all()[:3]), a.status] for a in assessments]
        page_data["note"] = "Live fraud assessments with explainable signals. Review via /api/v1/fraud-assessments/{id}/review/ (staff only)."
    elif page == "payments":
        from apps.payments.models import PaymentTransaction, Payout
        txs = PaymentTransaction.objects.all()[:25]
        payouts = Payout.objects.all()[:25]
        demo_rows = [[t.reference, f"{t.currency} {t.amount}", t.status, t.provider_reference or "", "Webhook confirmed" if t.status == "success" else "Pending/failed"] for t in txs] + [[f"PAYOUT {str(p.pk)[:8]}", f"{p.currency} {p.amount}", p.status, str(p.provider_reference or ""), "Provider reference"] for p in payouts]
        page_data["note"] = "Live payment transactions and payouts. Status changes only via verified webhook/staff."
    elif page == "finance":
        from apps.finance.models import LedgerEntry, LedgerAccount
        accounts = LedgerAccount.objects.all()[:25]
        entries = LedgerEntry.objects.all()[:25]
        demo_rows = [[a.code, a.name, a.type, "", "Ledger account"] for a in accounts] + [[e.entry_group, e.account.code, "DEBIT" if e.is_debit else "CREDIT", f"{e.amount}", str(e.created_at.date())] for e in entries]
        page_data["note"] = "Live double-entry ledger. Every credit has a matching debit in the same entry group."
    elif page == "wallet":
        from apps.wallet.models import Wallet, WalletTransaction
        wallets = Wallet.objects.all()[:25]
        txs = WalletTransaction.objects.all()[:25]
        demo_rows = [[str(w.creator_id)[:8], f"{w.currency} {w.balance}", str(w.updated_at.date()), "Wallet balance"] for w in wallets] + [[str(t.wallet_id)[:8], t.type, f"{t.amount}", f"Bal {t.balance_after}", str(t.created_at.date())] for t in txs]
        page_data["note"] = "Live wallets and wallet transactions. Credited only from confirmed payouts/escrow release."
    elif page == "partnerships":
        from apps.partnerships.models import Partnership, Document
        parts = Partnership.objects.all()[:25]
        docs = Document.objects.all()[:25]
        demo_rows = [[p.title, f"{p.brand.company_name} x {p.creator.display_name}", p.status, str(p.signed_at.date()) if p.signed_at else "", "E-sig document reference"] for p in parts] + [[d.title, d.reference, d.status, str(d.signed_at.date()) if d.signed_at else "", "Signature via provider only"] for d in docs]
        page_data["note"] = "Live partnerships and signature documents. Execution requires a verified provider signature."
    elif page == "disputes":
        from apps.disputes.models import Dispute
        ds = Dispute.objects.all()[:25]
        demo_rows = [[str(d.pk)[:8], d.category, d.status, d.decision or "", str(d.created_at.date())] for d in ds]
        page_data["note"] = "Live disputes. Decisions require staff/admin and a reason (via API)."
    else:
        demo_rows = DEMO_ROWS.get("campaigns") or []
    return render(request, "admin_dashboard/page.html", {"page_key": page, "page": page_data, "demo_rows": demo_rows, "area": "admin"})
