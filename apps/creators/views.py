from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from apps.accounts.models import User
from apps.campaigns.models import Campaign
from apps.content_marketplace.models import ContentListing
from apps.content_marketplace import services as market_services
from apps.creators.models import CreatorProfile
from apps.deliverables.models import Deliverable
from apps.messaging.models import Conversation
from apps.messaging import services as messaging_services
from apps.notifications.models import Notification
from apps.reservations.models import Reservation
from apps.reservations import services as reservation_services
from apps.social_accounts.models import SocialAccount
from apps.submissions.models import Submission
from apps.submissions import services as submission_services
from .forms import CreatorProfileForm, ListingForm, SocialAccountForm, SubmissionPreviewForm
from .pages import PAGE_DATA, DEMO_ROWS


def _err(request, exc):
    msgs = exc.messages if hasattr(exc, "messages") else [str(exc)]
    messages.error(request, "; ".join(msgs))


def _csv(v):
    return [x.strip() for x in (v or "").split(",") if x.strip()]


def _profile(user):
    return CreatorProfile.objects.filter(user=user).first()


@login_required
def dashboard(request, page="overview"):
    if request.user.role != User.Role.CREATOR:
        raise PermissionDenied
    if request.user.suspended_at or not request.user.is_active:
        raise PermissionDenied("This account is suspended.")
    page = page if page in PAGE_DATA else "overview"
    profile = _profile(request.user)
    ctx = {"page_key": page, "area": "creator", "profile": profile}

    if request.method == "POST":
        action = request.POST.get("action", "")
        try:
            if action == "reserve" and profile:
                campaign = Campaign.objects.get(pk=request.POST["campaign_id"])
                reservation_services.reserve_campaign(campaign=campaign, creator_profile=profile, actor=request.user, idempotency_key=request.POST.get("idempotency_key", ""))
                messages.success(request, "Place held. Complete the next step before the hold expires.")
                return redirect("creator:campaigns")
            if action == "withdraw" and profile:
                r = Reservation.objects.get(pk=request.POST["reservation_id"], creator=profile)
                reservation_services.withdraw_reservation(reservation=r, actor=request.user, reason=request.POST.get("reason", ""))
                messages.success(request, "Reservation withdrawn; capacity released where policy allows.")
                return redirect("creator:campaigns")
            if action == "submit_work" and profile:
                deliverable = Deliverable.objects.get(pk=request.POST["deliverable_id"], creator=profile)
                submission_services.create_submission(participant=deliverable.participant, deliverable=deliverable, actor=request.user, url=request.POST.get("content_url", ""), platform=request.POST.get("platform", ""), caption=request.POST.get("caption", ""))
                messages.success(request, "Submission saved for brand review. Performance metrics, if any, are labelled by source and are not API-verified in this phase.")
                return redirect("creator:submissions")
            if action == "create_listing" and profile:
                form = ListingForm(request.POST)
                if form.is_valid():
                    d = form.cleaned_data
                    listing = market_services.create_listing(creator_profile=profile, actor=request.user, title=d["title"], description=d["description"], published_url=d["published_url"], category=d["category"], asking_price=d["asking_price"], currency=d["currency"], rights_declaration=d["rights_declaration"])
                    if d["submit_for_review"]:
                        market_services.submit_listing_for_review(listing=listing, actor=request.user)
                    messages.success(request, "Listing saved.")
                    return redirect("creator:marketplace")
                messages.error(request, "Please correct the listing form.")
                ctx["listing_form"] = form
            if action == "archive_listing" and profile:
                listing = ContentListing.objects.get(pk=request.POST["listing_id"], creator=profile)
                market_services.archive_listing(listing=listing, actor=request.user)
                messages.success(request, "Listing archived.")
                return redirect("creator:marketplace")
            if action == "update_profile" and profile:
                profile.display_name = request.POST.get("display_name", profile.display_name)[:120]
                profile.bio = request.POST.get("bio", "")
                profile.country = request.POST.get("country", "")
                profile.city = request.POST.get("city", "")
                profile.niche = request.POST.get("niche", "")
                profile.profile_image = request.POST.get("profile_image", "")
                profile.categories = _csv(request.POST.get("categories", ""))
                profile.languages = _csv(request.POST.get("languages", ""))
                profile.platforms = _csv(request.POST.get("platforms", ""))
                profile.portfolio_links = _csv(request.POST.get("portfolio_links", ""))
                profile.is_public = bool(request.POST.get("is_public"))
                from apps.accounts.services import creator_profile_completion
                profile.profile_complete = creator_profile_completion(profile)
                profile.save()
                messages.success(request, "Profile updated.")
                return redirect("creator:profile")
            if action == "add_social" and profile:
                form = SocialAccountForm(request.POST)
                if form.is_valid():
                    SocialAccount.objects.create(creator=profile, platform=form.cleaned_data["platform"], handle=form.cleaned_data["handle"], profile_url=form.cleaned_data["profile_url"], verification_status=SocialAccount.Verification.UNVERIFIED)
                    messages.info(request, "Social account saved as unverified. Entering a handle is not proof of ownership.")
                    return redirect("creator:profile")
                messages.error(request, "Please correct the social account form.")
            if action == "record_metric" and profile:
                from apps.reservations.models import Participant
                participant = Participant.objects.get(pk=request.POST["participant_id"], creator=profile)
                submission_services.record_metric_snapshot(participant=participant, actor=request.user, views=request.POST.get("views", 0), likes=request.POST.get("likes", 0), comments=request.POST.get("comments", 0), shares=request.POST.get("shares", 0), platform=request.POST.get("platform", ""), external_content_reference=request.POST.get("external_content_reference", ""))
                messages.info(request, "Metric snapshot recorded as manually entered / unverified. It is not API-verified.")
                return redirect("creator:analytics")
            if action == "mark_notification_read":
                Notification.objects.filter(pk=request.POST["notification_id"], recipient=request.user).update(is_read=True)
                return redirect("creator:notifications")
            if action == "request_social_verification" and profile:
                from apps.verification.services import request_social_verification
                account = SocialAccount.objects.get(pk=request.POST["social_account_id"], creator=profile)
                req_obj, code = request_social_verification(social_account=account, actor=request.user, evidence_url=request.POST.get("evidence_url", ""), evidence_note=request.POST.get("evidence_note", ""))
                messages.info(request, f"Verification requested. Display code {code} on your profile, then submit evidence for staff review. Status: pending (not verified).")
                return redirect("creator:profile")
            if action == "send_message":
                conv = Conversation.objects.get(pk=request.POST["conversation_id"])
                messaging_services.send_message(conversation=conv, actor=request.user, body=request.POST.get("body", ""))
                return redirect("creator:messages")
            if action == "create_conversation":
                other = User.objects.get(pk=request.POST["other_user_id"])
                messaging_services.get_or_create_conversation(users=[other], actor=request.user, subject=request.POST.get("subject", ""))
                return redirect("creator:messages")
        except (ValidationError, PermissionDenied, ValueError, KeyError) as exc:
            if isinstance(exc, PermissionDenied):
                messages.error(request, str(exc))
            else:
                _err(request, exc)
            return redirect(request.path)

    # Real data for implemented pages; demo fallback otherwise (clearly labelled in PAGE_DATA notes)
    page_data = dict(PAGE_DATA[page])
    demo_rows = DEMO_ROWS.get(page, [])
    ctx["submission_form"] = SubmissionPreviewForm()

    if page == "discover":
        camps = Campaign.objects.filter(status=Campaign.Status.PUBLISHED).select_related("brand")[:25]
        if request.GET.get("q"):
            camps = camps.filter(title__icontains=request.GET["q"])
        ctx["campaigns"] = camps
        ctx["capacity_map"] = {c.pk: reservation_services.capacity_info(c) for c in camps}
        demo_rows = [[c.title, c.campaign_type, f"{c.currency} {c.reward_per_creator} / creator", f"{reservation_services.capacity_info(c)['available']} of {c.max_capacity} places available", f"Views ≥ {c.minimum_views} · Likes ≥ {c.minimum_likes}", str(c.status)] for c in camps]
        page_data["note"] = "Live published campaigns from the database."
    elif page == "campaigns" and profile:
        reservations = Reservation.objects.filter(creator=profile).select_related("campaign")[:25]
        ctx["reservations"] = reservations
        demo_rows = [[r.campaign.title, r.status, f"Held until {r.expires_at}" if r.expires_at else "No expiry (approved/submitted)", r.terms_version.terms_version_label if r.terms_version else "", "Live record"] for r in reservations]
        page_data["note"] = "Your live reservations. Approved places permanently occupy capacity."
    elif page == "submissions" and profile:
        ctx["deliverables"] = Deliverable.objects.filter(creator=profile).select_related("campaign", "participant")[:25]
        subs = Submission.objects.filter(creator=profile).select_related("campaign", "deliverable")[:25]
        ctx["submissions"] = subs
        demo_rows = [[s.campaign.title, s.platform or s.deliverable.title, s.url or "(file)", s.status, s.feedback or s.rejection_reason or "Awaiting brand review"] for s in subs]
        page_data["note"] = "Your live submissions and review history. Content approval is separate from performance qualification."
    elif page == "marketplace" and profile:
        listings = ContentListing.objects.filter(creator=profile)[:25]
        ctx["listings"] = listings
        ctx.setdefault("listing_form", ListingForm())
        demo_rows = [[l.title, f"{l.currency} {l.asking_price}", l.category, l.status, "Live listing"] for l in listings]
        page_data["note"] = "Your live listings. Publishing requires staff moderation checks and a rights declaration."
    elif page == "profile":
        ctx["profile_form"] = CreatorProfileForm(instance=profile) if profile else None
        ctx["social_form"] = SocialAccountForm()
        ctx["social_accounts"] = SocialAccount.objects.filter(creator=profile) if profile else SocialAccount.objects.none()
        if profile:
            demo_rows = [[s.platform, s.handle, s.profile_url, s.verification_status, "Unverified unless staff-verified"] for s in ctx["social_accounts"]]
            page_data["note"] = "Your profile and social accounts (ownership unverified unless marked verified)."
    elif page == "analytics" and profile:
        from apps.reservations.models import Participant
        participants = Participant.objects.filter(creator=profile).select_related("campaign")[:25]
        ctx["participants"] = participants
        ctx["qualifications"] = {p.pk: submission_services.qualification_status(p) for p in participants}
        demo_rows = []
        for p in participants:
            snap = submission_services.latest_snapshot(p)
            q = ctx["qualifications"][p.pk]
            demo_rows.append([p.campaign.title, f"{snap.views} views" if snap else "No snapshot", f"{snap.likes} likes" if snap else "—", f"Views ≥ {p.campaign.minimum_views}", f"Likes ≥ {p.campaign.minimum_likes} · {'QUALIFIED' if q['qualified'] else q['reason']}"])
        page_data["note"] = "Manual/unverified metric snapshots only in this phase — not API-verified. All thresholds must be met."
    elif page == "reputation" and profile:
        from apps.reputation.services import recompute_reputation
        rep = recompute_reputation(profile)
        ctx["reputation"] = rep
        demo_rows = [[profile.display_name, f"Score {rep.score if rep.score is not None else '—'}", f"{rep.approved_submissions} approved / {rep.rejected_submissions} rejected", f"On-time {rep.on_time_rate if rep.on_time_rate is not None else '—'}%", f"{rep.completed_campaigns} completed campaigns"]]
        page_data["note"] = "Live reputation computed from your review history (80% approval rate + 20% on-time)."
        page_data["stats"] = [("Reputation score", str(rep.score) if rep.score is not None else "—", "80% approval + 20% on-time"), ("Approved submissions", str(rep.approved_submissions), "Live count"), ("Rejected", str(rep.rejected_submissions), "With reasons recorded"), ("Completed campaigns", str(rep.completed_campaigns), "Approved/completed participations")]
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
    return render(request, "creator/page.html", ctx)
