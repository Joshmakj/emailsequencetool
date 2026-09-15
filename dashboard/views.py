import os
import json
import re
import base64
import binascii
import random
import smtplib
import uuid
from email.utils import formataddr
from datetime import timedelta, time as dt_time
from functools import wraps
from urllib.parse import quote
import urllib.request
import urllib.error
from zoneinfo import ZoneInfo

import pandas as pd
from django.conf import settings
from django.core.cache import cache
from django.core import signing
from django.core.mail import EmailMultiAlternatives
from django.core.signing import BadSignature, SignatureExpired, TimestampSigner
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import FileResponse, HttpResponse, JsonResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.templatetags.static import static
from django.utils.html import escape, strip_tags
from django.utils import timezone
from django.db import transaction
from django.db.models import Q, Count, Max
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.clickjacking import xframe_options_sameorigin

from .models import (
    Contact,
    EmailTemplate,
    EmailSequenceCampaign,
    EmailSequenceEvent,
    EmailSequenceQueue,
    EmailSequenceRecipient,
    EmailSequenceStep,
    EmailSequenceStepVariant,
    SequenceNode,
    OutboundEmail,
)
from .template_presets import get_template_preset, list_template_presets


signer = TimestampSigner(salt="falayn-unsubscribe")
tracking_signer = TimestampSigner(salt="falayn-tracking")


def _enforce_page_auth(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if getattr(settings, "REQUIRE_LOGIN_FOR_APP", False) and not request.user.is_authenticated:
            return HttpResponse("Authentication required.", status=401)
        _maybe_tick_sequences_on_request()
        return view_func(request, *args, **kwargs)

    return _wrapped


def _enforce_write_auth(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if getattr(settings, "REQUIRE_LOGIN_FOR_APP", False) and not request.user.is_authenticated:
            return JsonResponse({"ok": False, "message": "Authentication required."}, status=401)

        write_key = _clean_value(getattr(settings, "APP_API_WRITE_KEY", ""))
        if write_key and not request.user.is_authenticated:
            incoming = _clean_value(request.headers.get("X-App-Write-Key"))
            if incoming != write_key:
                return JsonResponse({"ok": False, "message": "Unauthorized API key."}, status=401)
        _maybe_tick_sequences_on_request()
        return view_func(request, *args, **kwargs)

    return _wrapped


def _display_sequence_name(campaign):
    campaign_id = int(getattr(campaign, "id", 0) or 0)
    fallback = f"Sequence #{campaign_id}" if campaign_id else "Sequence"
    raw = _clean_value(getattr(campaign, "sender_name", ""))
    if not raw:
        return fallback
    if raw.lower() in {"falayn team", "new sequence"}:
        return fallback
    return raw


def _normalize_sequence_sender_name(value, campaign_id=None):
    raw = _clean_value(value)
    if raw and raw.lower() not in {"falayn team", "new sequence"}:
        return raw
    if campaign_id:
        return f"Sequence #{int(campaign_id)}"
    return ""


def _truthy_value(value):
    if isinstance(value, bool):
        return value
    raw = _clean_value(value).lower()
    return raw in {"1", "true", "yes", "on"}


@_enforce_page_auth
def home(request):
    total_contacts = Contact.objects.count()
    sent_emails = OutboundEmail.objects.filter(status=OutboundEmail.STATUS_SENT).count()
    failed_emails = EmailSequenceQueue.objects.filter(status=EmailSequenceQueue.STATUS_FAILED).count()
    active_automations = EmailSequenceCampaign.objects.filter(
        is_automation=True,
        status=EmailSequenceCampaign.STATUS_RUNNING,
    ).count()
    recent_campaigns = []
    campaign_qs = (
        EmailSequenceCampaign.objects.filter(is_automation=False)
        .prefetch_related("recipients__contact")
        .order_by("-updated_at")[:5]
    )
    for campaign in campaign_qs:
        recipient_count = campaign.recipients.count()
        campaign_sent = OutboundEmail.objects.filter(
            campaign=campaign,
            status=OutboundEmail.STATUS_SENT,
        ).count()
        campaign_opened = OutboundEmail.objects.filter(campaign=campaign, opened_once=True).count()
        campaign_clicked = OutboundEmail.objects.filter(campaign=campaign, clicked_once=True).count()
        campaign_unsubscribed = campaign.recipients.filter(contact__is_unsubscribed=True).count()
        open_rate = round((campaign_opened / campaign_sent) * 100, 2) if campaign_sent else 0.0
        click_rate = round((campaign_clicked / campaign_sent) * 100, 2) if campaign_sent else 0.0
        recent_campaigns.append(
            {
                "name": _display_sequence_name(campaign),
                "recipients": recipient_count,
                "open_rate": open_rate,
                "click_rate": click_rate,
                "unsubscribed": campaign_unsubscribed,
            }
        )
    if not recent_campaigns:
        recent_sent = OutboundEmail.objects.filter(status=OutboundEmail.STATUS_SENT).order_by("-updated_at")[:5]
        for item in recent_sent:
            recipient_count = len(_split_recipients(item.to_emails or ""))
            recent_campaigns.append(
                {
                    "name": item.subject or "Sent email",
                    "recipients": recipient_count,
                    "open_rate": 100.0 if item.opened_once else 0.0,
                    "click_rate": 100.0 if item.clicked_once else 0.0,
                    "unsubscribed": 0,
                }
            )
    if not recent_campaigns:
        for contact in Contact.objects.order_by("-updated_at")[:5]:
            recent_campaigns.append(
                {
                    "name": contact.email,
                    "recipients": 1,
                    "open_rate": 0.0,
                    "click_rate": 0.0,
                    "unsubscribed": 1 if contact.is_unsubscribed else 0,
                }
            )

    recent_sequences = []
    sequence_qs = (
        EmailSequenceCampaign.objects.filter(is_automation=True)
        .prefetch_related("recipients__contact")
        .order_by("-updated_at")[:5]
    )
    for campaign in sequence_qs:
        seq_sent = OutboundEmail.objects.filter(
            campaign=campaign,
            status=OutboundEmail.STATUS_SENT,
        ).count()
        seq_opened = OutboundEmail.objects.filter(campaign=campaign, opened_once=True).count()
        seq_clicked = OutboundEmail.objects.filter(campaign=campaign, clicked_once=True).count()
        seq_replied = campaign.recipients.filter(has_replied=True).count()
        recent_sequences.append(
            {
                "name": _display_sequence_name(campaign),
                "activity": f"Sent {seq_sent}, Opened {seq_opened}, Clicked {seq_clicked}, Replied {seq_replied}",
            }
        )
    if not recent_sequences:
        for contact in Contact.objects.order_by("-updated_at")[:5]:
            recent_sequences.append(
                {
                    "name": contact.email,
                    "activity": "Candidate added recently",
                }
            )

    email_activity = {
        "sent": sent_emails,
        "open": OutboundEmail.objects.filter(opened_once=True).count(),
        "click": OutboundEmail.objects.filter(clicked_once=True).count(),
    }

    return render(
        request,
        "index.html",
        {
            "current_view": "home",
            "dashboard_stats": {
                "total_contacts": total_contacts,
                "sent_emails": sent_emails,
                "failed_emails": failed_emails,
                "active_automations": active_automations,
            },
            "recent_campaign_rows": recent_campaigns,
            "recent_sequence_rows": recent_sequences,
            "email_activity": email_activity,
        },
    )


@_enforce_page_auth
def marketing_email(request):
    requested_keys = [
        "welcome_to_falayn",
        "follow_up_email",
        "job_application_acknowledgement",
        "interview_invitation",
        "interview_reminder",
        "job_offer_email",
        "candidate_rejection_email",
        "password_reset_email",
        "account_verification_email",
    ]
    by_key = {str(item.get("key") or ""): item for item in list_template_presets()}
    preset_cards = [by_key[key] for key in requested_keys if key in by_key]
    preview_by_key = {
        "finbank": "finbank.svg",
        "canva_finbank_account_ready": "finbank.svg",
        "finbank_xhtml_imported": "finbank.svg",
        "finbank_user_template_1": "finbank.svg",
        "finbank_user_template_2": "finbank.svg",
        "finbank_user_template_3": "finbank.svg",
        "company_newsletter": "company_newsletter.svg",
        "appointment_reminder": "appointment_reminder.svg",
        "q3_sales_report": "q3_sales_report.svg",
        "brand_story": "brand_story.svg",
        "co_lab_invite": "co_lab_invite.svg",
        "big_launch_week": "big_launch_week.svg",
        "marketing_blast": "marketing_blast.svg",
        "savvy_finance": "savvy_finance.svg",
        "streamline_winback_offer": "marketing_blast.svg",
    }
    for card in preset_cards:
        key = str(card.get("key") or "")
        filename = preview_by_key.get(key, "")
        if not filename:
            if "newsletter" in key:
                filename = "company_newsletter.svg"
            elif "invite" in key:
                filename = "co_lab_invite.svg"
            elif "launch" in key or "promo" in key or "blast" in key:
                filename = "big_launch_week.svg"
            elif "reminder" in key:
                filename = "appointment_reminder.svg"
            elif "report" in key or "digest" in key or "finance" in key:
                filename = "q3_sales_report.svg"
            elif "story" in key or "brand" in key:
                filename = "brand_story.svg"
            else:
                filename = "marketing_blast.svg"
        card["preview_url"] = static(f"images/template-previews/{filename}")
    return render(
        request,
        "marketing_email.html",
        {
            "current_view": "marketing_email",
            "preset_cards": preset_cards,
        },
    )


@_enforce_page_auth
@xframe_options_sameorigin
def email_builder_new(request):
    requested_template_mode = _clean_value(request.GET.get("template_mode")).lower() in {"1", "true", "yes", "template"}
    if requested_template_mode:
        cleaned = request.GET.copy()
        cleaned.pop("template_mode", None)
        query = cleaned.urlencode()
        target = reverse("email_builder_new")
        return HttpResponseRedirect(f"{target}?{query}" if query else target)

    template_key = (request.GET.get("template") or request.GET.get("template_key") or "").strip().lower()
    popup_mode = _clean_value(request.GET.get("popup_mode")).lower() in {"1", "true", "yes", "popup"}
    preset = get_template_preset(template_key)
    context = {
        "current_view": "marketing_email",
        # The builder already provides its own editor chrome, so keep base nav/sidebar hidden.
        "minimal_layout": True,
        "popup_mode": popup_mode,
        "recipient_suggestions": [
            {
                "email": (contact.email or "").strip().lower(),
                "name": f"{(contact.first_name or '').strip()} {(contact.last_name or '').strip()}".strip(),
            }
            for contact in Contact.objects.all().order_by("first_name", "last_name", "email")[:500]
            if (contact.email or "").strip()
        ],
    }
    if preset:
        preset_subject = preset.get("subject", "") or ""
        if "your account is ready" in preset_subject.lower():
            preset_subject = preset_subject.replace("Your account is ready", "").replace("your account is ready", "").strip(" .:-")
        context.update(
            {
                "template_key": template_key,
                "initial_subject": preset_subject,
                "initial_body_html": preset.get("body_html", ""),
            }
        )
    return render(request, "email_builder.html", context)


@_enforce_page_auth
@xframe_options_sameorigin
def email_template_preview(request):
    template_key = (request.GET.get("template") or request.GET.get("template_key") or "").strip().lower()
    preset = get_template_preset(template_key)

    if not preset:
        return HttpResponse("Template not found.", status=404)

    label = preset.get("label", "Template Preview")
    body_html = preset.get("body_html", "") or "<p>No preview content available.</p>"
    preview_html = f"""<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>{label}</title>
    <style>
      body {{
        margin: 0;
        padding: 28px 14px;
        background:
          radial-gradient(circle at 90% -10%, #d8ecff 0%, transparent 36%),
          radial-gradient(circle at 8% 108%, #ffe6f3 0%, transparent 38%),
          linear-gradient(180deg, #f7f2fb 0%, #f1ecf7 100%);
        font-family: "Manrope", "Plus Jakarta Sans", Arial, Helvetica, sans-serif;
      }}
      .preview-wrap {{
        max-width: 820px;
        margin: 0 auto;
        background: #fff;
        border: 1px solid #e6d8e2;
        border-radius: 16px;
        padding: 14px;
        box-shadow: 0 20px 50px rgba(76, 19, 60, 0.12);
      }}
      .preview-wrap > * {{
        width: 100% !important;
        max-width: 100% !important;
      }}
      @media (max-width: 768px) {{
        body {{
          padding: 16px 8px;
        }}
        .preview-wrap {{
          border-radius: 12px;
          padding: 8px;
        }}
      }}
    </style>
  </head>
  <body>
    <div class="preview-wrap">
      {body_html}
    </div>
  </body>
</html>"""
    return HttpResponse(preview_html)


@_enforce_page_auth
def email_template_data(request):
    template_key = (request.GET.get("template") or request.GET.get("template_key") or "").strip().lower()
    preset = get_template_preset(template_key)
    if not preset:
        return JsonResponse({"ok": False, "message": "Template not found."}, status=404)
    return JsonResponse(
        {
            "ok": True,
            "template_key": template_key,
            "subject": preset.get("subject", ""),
            "body_html": preset.get("body_html", ""),
        }
    )


@_enforce_write_auth
@require_POST
def save_user_template(request):
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "message": "Invalid JSON payload."}, status=400)

    name = _clean_value(payload.get("name"))
    subject = _clean_value(payload.get("subject"))
    body_html = str(payload.get("body_html") or "").strip()

    if not name:
        return JsonResponse({"ok": False, "message": "Template name required."}, status=400)
    if not body_html:
        return JsonResponse({"ok": False, "message": "Template body is empty."}, status=400)

    template = EmailTemplate.objects.create(
        name=name[:150],
        subject=subject[:255],
        body_html=body_html,
    )
    return JsonResponse({"ok": True, "id": template.id, "name": template.name})


@_enforce_page_auth
@require_GET
def get_user_templates(request):
    rows = list(
        EmailTemplate.objects.order_by("-updated_at", "-id").values(
            "id",
            "name",
            "subject",
            "updated_at",
        )[:200]
    )
    payload = [
        {
            "id": row["id"],
            "name": row.get("name") or "",
            "subject": row.get("subject") or "",
            "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else "",
        }
        for row in rows
    ]
    return JsonResponse({"ok": True, "templates": payload})


@_enforce_page_auth
@require_GET
def load_user_template(request):
    template_id_raw = _clean_value(request.GET.get("id"))
    if not template_id_raw.isdigit():
        return JsonResponse({"ok": False, "message": "Template id required."}, status=400)

    template = EmailTemplate.objects.filter(id=int(template_id_raw)).first()
    if not template:
        return JsonResponse({"ok": False, "message": "Template not found."}, status=404)

    return JsonResponse(
        {
            "ok": True,
            "id": template.id,
            "name": template.name,
            "subject": template.subject or "",
            "body_html": template.body_html or "",
        }
    )


@_enforce_page_auth
def email_sequence(request):
    campaign_prefill = None
    sequence_title = ""
    campaign_id_raw = _clean_value(request.GET.get("campaign_id"))
    if campaign_id_raw.isdigit():
        campaign = (
            EmailSequenceCampaign.objects.filter(
                id=int(campaign_id_raw),
                is_automation=False,
            )
            .prefetch_related("steps__variants", "recipients")
            .first()
        )
        if campaign:
            if _clean_value(campaign.sender_name):
                sequence_title = _clean_value(campaign.sender_name)
            steps_payload = []
            for step in campaign.steps.order_by("step_number"):
                steps_payload.append(
                    {
                        "step_number": step.step_number,
                        "delay_days": step.delay_days,
                        "subject": step.subject,
                        "body_html": step.body_html,
                        "condition_type": step.condition_type,
                        "condition_wait_value": step.condition_wait_value,
                        "condition_wait_unit": step.condition_wait_unit,
                        "on_true_action": step.on_true_action,
                        "on_false_action": step.on_false_action,
                        "max_resends": step.max_resends,
                        "resend_delay_value": step.resend_delay_value,
                        "resend_delay_unit": step.resend_delay_unit,
                        "ab_enabled": step.ab_enabled,
                        "ab_winner_variant": step.ab_winner_variant,
                        "variants": list(
                            step.variants.order_by("variant_key").values(
                                "variant_key",
                                "subject",
                                "body_html",
                                "weight",
                                "is_active",
                            )
                        ),
                    }
                )
            nodes_payload = [
                {
                    "id": str(node.id),
                    "type": node.node_type,
                    "next": str(node.next_node) if node.next_node else None,
                    "true": str(node.true_node) if node.true_node else None,
                    "false": str(node.false_node) if node.false_node else None,
                    "name": node.name or "",
                    "subject": node.subject,
                    "body_html": node.body_html,
                    "delay_days": int(node.delay_days or 0),
                    "delay_value": int(node.delay_value or 0),
                    "delay_unit": _clean_value(node.delay_unit).lower() or "days",
                    "condition_type": node.condition_type,
                    "pos_x": int(node.pos_x or 0),
                    "pos_y": int(node.pos_y or 0),
                }
                for node in campaign.nodes.order_by("created_at")
            ]
            campaign_prefill = {
                "id": campaign.id,
                "sender_name": campaign.sender_name,
                "sender_email": campaign.sender_email,
                "template_key": campaign.template_key,
                "status": campaign.status,
                "advanced_mode": campaign.advanced_mode,
                "weekdays_only": campaign.weekdays_only,
                "preferred_send_hour": campaign.preferred_send_hour,
                "preferred_send_minute": campaign.preferred_send_minute,
                "ab_test_sample_size": campaign.ab_test_sample_size,
                "steps": steps_payload,
                "start_node": str(campaign.start_node) if campaign.start_node else None,
                "nodes": nodes_payload,
                "selected_ids": [
                    str(contact_id)
                    for contact_id in campaign.recipients.order_by("id").values_list("contact_id", flat=True)
                ],
            }

    contacts = Contact.objects.all().order_by("first_name", "last_name", "email")[:300]
    return render(
        request,
        "email_sequence.html",
        {
            "current_view": "sequences",
            "minimal_layout": True,
            "contacts": contacts,
            "sequence_title": sequence_title,
            "sender_name": "Falayn Team",
            "sender_email": "",
            "campaign_prefill": campaign_prefill,
        },
    )


@_enforce_page_auth
def automation_sequence(request):
    campaign_prefill = None
    campaign_id_raw = _clean_value(request.GET.get("campaign_id"))
    if campaign_id_raw.isdigit():
        campaign = (
            EmailSequenceCampaign.objects.filter(
                id=int(campaign_id_raw),
                is_automation=True,
            )
            .prefetch_related("steps__variants", "recipients")
            .first()
        )
        if campaign:
            steps_payload = []
            for step in campaign.steps.order_by("step_number"):
                steps_payload.append(
                    {
                        "step_number": step.step_number,
                        "delay_days": step.delay_days,
                        "subject": step.subject,
                        "body_html": step.body_html,
                        "condition_type": step.condition_type,
                        "condition_wait_value": step.condition_wait_value,
                        "condition_wait_unit": step.condition_wait_unit,
                        "on_true_action": step.on_true_action,
                        "on_false_action": step.on_false_action,
                        "max_resends": step.max_resends,
                        "resend_delay_value": step.resend_delay_value,
                        "resend_delay_unit": step.resend_delay_unit,
                        "ab_enabled": step.ab_enabled,
                        "ab_winner_variant": step.ab_winner_variant,
                        "variants": list(
                            step.variants.order_by("variant_key").values(
                                "variant_key",
                                "subject",
                                "body_html",
                                "weight",
                                "is_active",
                            )
                        ),
                    }
                )
            nodes_payload = [
                {
                    "id": str(node.id),
                    "type": node.node_type,
                    "next": str(node.next_node) if node.next_node else None,
                    "true": str(node.true_node) if node.true_node else None,
                    "false": str(node.false_node) if node.false_node else None,
                    "name": node.name or "",
                    "subject": node.subject,
                    "body_html": node.body_html,
                    "delay_days": int(node.delay_days or 0),
                    "delay_value": int(node.delay_value or 0),
                    "delay_unit": _clean_value(node.delay_unit).lower() or "days",
                    "condition_type": node.condition_type,
                    "pos_x": int(node.pos_x or 0),
                    "pos_y": int(node.pos_y or 0),
                }
                for node in campaign.nodes.order_by("created_at")
            ]
            campaign_prefill = {
                "id": campaign.id,
                "status": campaign.status,
                "advanced_mode": campaign.advanced_mode,
                "weekdays_only": campaign.weekdays_only,
                "preferred_send_hour": campaign.preferred_send_hour,
                "preferred_send_minute": campaign.preferred_send_minute,
                "ab_test_sample_size": campaign.ab_test_sample_size,
                "trigger_type": _clean_value(campaign.trigger_type) or "user_signup",
                "steps": steps_payload,
                "start_node": str(campaign.start_node) if campaign.start_node else None,
                "nodes": nodes_payload,
                "selected_ids": [
                    str(contact_id)
                    for contact_id in campaign.recipients.order_by("id").values_list("contact_id", flat=True)
                ],
            }

    contacts = Contact.objects.all().order_by("first_name", "last_name", "email")[:300]
    sender_email = getattr(settings, "DEFAULT_FROM_EMAIL", "") or getattr(settings, "EMAIL_HOST_USER", "") or ""
    return render(
        request,
        "automation_sequence.html",
        {
            "current_view": "automations",
            "minimal_layout": True,
            "contacts": contacts,
            "sender_name": "Falayn Team",
            "sender_email": sender_email,
            "campaign_prefill": campaign_prefill,
            "trigger_type": (campaign_prefill or {}).get("trigger_type", "user_signup"),
            "trigger_options": _automation_trigger_choices(),
        },
    )


@ensure_csrf_cookie
@_enforce_page_auth
def sequences(request):
    sequence_qs = (
        EmailSequenceCampaign.objects.annotate(recipient_count=Count("recipients"))
        .filter(
            is_automation=False,
        )
        .prefetch_related("steps", "nodes")
        .order_by("-updated_at")[:300]
    )

    condition_labels = {
        EmailSequenceStep.CONDITION_ALWAYS: "Always",
        EmailSequenceStep.CONDITION_OPENED: "Opened",
        EmailSequenceStep.CONDITION_NOT_OPENED: "Not Opened",
        EmailSequenceStep.CONDITION_CLICKED: "Clicked",
        EmailSequenceStep.CONDITION_NOT_CLICKED: "Not Clicked",
        EmailSequenceStep.CONDITION_REPLIED: "Replied",
        EmailSequenceStep.CONDITION_APPLIED: "Applied",
    }

    rows = []
    for sequence in sequence_qs:
        sent_total = sequence.outbound_emails.filter(status=OutboundEmail.STATUS_SENT).count()
        steps_count = sequence.steps.count()
        if steps_count == 0 and bool(getattr(sequence, "start_node", None)):
            # Graph-builder sequences store flow in nodes instead of EmailSequenceStep rows.
            steps_count = sequence.nodes.count()
        display_name = _display_sequence_name(sequence)
        if (
            sequence.status == EmailSequenceCampaign.STATUS_DRAFT
            and steps_count == 0
            and sent_total == 0
            and int(getattr(sequence, "recipient_count", 0) or 0) == 0
            and display_name.startswith("Sequence #")
        ):
            continue
        ordered_steps = list(sequence.steps.all())
        first_step = ordered_steps[0] if ordered_steps else None
        has_ab = any(bool(step.ab_enabled) for step in ordered_steps)
        condition_text = ""
        if first_step and first_step.condition_type != EmailSequenceStep.CONDITION_ALWAYS:
            condition_text = condition_labels.get(first_step.condition_type, "Condition")
        summary_tags = [
            f"Recipients: {int(getattr(sequence, 'recipient_count', 0) or 0)}",
            f"Steps: {steps_count}",
            f"Sent: {sent_total}",
        ]
        if has_ab:
            summary_tags.append("A/B Test")
        if condition_text:
            summary_tags.append(f"Condition: {condition_text}")

        rows.append(
            {
                "id": sequence.id,
                "name": display_name,
                "status": sequence.get_status_display(),
                "status_key": sequence.status,
                "steps_count": steps_count,
                "total_emails": sent_total,
                "created_label": timezone.localtime(sequence.created_at).strftime("%b %d, %Y"),
                "created_time": timezone.localtime(sequence.created_at).strftime("%I:%M %p"),
                "summary_tags": summary_tags,
                "can_pause": sequence.status == EmailSequenceCampaign.STATUS_RUNNING,
                "can_run": sequence.status in {
                    EmailSequenceCampaign.STATUS_SCHEDULED,
                    EmailSequenceCampaign.STATUS_PAUSED,
                },
            }
        )

    context = {
        "current_view": "sequences",
        "rows": rows,
    }
    return render(request, "sequences.html", context)


@_enforce_page_auth
def sequence_analytics(request):
    campaigns_qs = (
        EmailSequenceCampaign.objects.filter(is_automation=False)
        .annotate(
            recipient_count=Count("recipients", distinct=True),
            step_count=Count("steps", distinct=True),
            node_count=Count("nodes", distinct=True),
        )
        .order_by("-updated_at")[:300]
    )
    campaigns = list(campaigns_qs)
    campaign_ids = [item.id for item in campaigns]

    event_totals = {
        "sent": 0,
        "opened": 0,
        "clicked": 0,
        "replied": 0,
        "applied": 0,
        "bounced": 0,
    }
    event_map = {}
    if campaign_ids:
        event_rows = (
            EmailSequenceEvent.objects.filter(campaign_id__in=campaign_ids)
            .values("campaign_id")
            .annotate(
                sent=Count("id", filter=Q(event_type=EmailSequenceEvent.TYPE_SENT)),
                opened=Count("id", filter=Q(event_type=EmailSequenceEvent.TYPE_OPENED)),
                clicked=Count("id", filter=Q(event_type=EmailSequenceEvent.TYPE_CLICKED)),
                replied=Count("id", filter=Q(event_type=EmailSequenceEvent.TYPE_REPLIED)),
                applied=Count("id", filter=Q(event_type=EmailSequenceEvent.TYPE_APPLIED)),
                bounced=Count("id", filter=Q(event_type=EmailSequenceEvent.TYPE_BOUNCED)),
                last_event_at=Max("event_time"),
            )
        )
        for row in event_rows:
            event_map[row["campaign_id"]] = row
            event_totals["sent"] += row["sent"] or 0
            event_totals["opened"] += row["opened"] or 0
            event_totals["clicked"] += row["clicked"] or 0
            event_totals["replied"] += row["replied"] or 0
            event_totals["applied"] += row["applied"] or 0
            event_totals["bounced"] += row["bounced"] or 0

    total_recipients = sum(int(item.recipient_count or 0) for item in campaigns)
    queue_pending = EmailSequenceQueue.objects.filter(
        campaign__is_automation=False,
        status__in=[EmailSequenceQueue.STATUS_PENDING, EmailSequenceQueue.STATUS_PROCESSING],
    ).count()
    queue_failed = EmailSequenceQueue.objects.filter(
        campaign__is_automation=False,
        status=EmailSequenceQueue.STATUS_FAILED,
    ).count()
    suppressed_recipients = EmailSequenceRecipient.objects.filter(
        campaign__is_automation=False,
        status=EmailSequenceRecipient.STATUS_SUPPRESSED,
    ).count()

    total_sent = event_totals["sent"]

    def _rate(part, whole):
        if not whole:
            return 0.0
        return round((part / whole) * 100, 2)

    rows = []
    for campaign in campaigns:
        metrics = event_map.get(campaign.id, {})
        sent = int(metrics.get("sent") or 0)
        opened = int(metrics.get("opened") or 0)
        clicked = int(metrics.get("clicked") or 0)
        replied = int(metrics.get("replied") or 0)
        applied = int(metrics.get("applied") or 0)
        bounced = int(metrics.get("bounced") or 0)
        step_total = int(campaign.step_count or 0)
        if step_total == 0 and bool(campaign.start_node):
            step_total = int(campaign.node_count or 0)
        rows.append(
            {
                "id": campaign.id,
                "name": _display_sequence_name(campaign),
                "status": campaign.get_status_display(),
                "status_key": campaign.status,
                "recipients": int(campaign.recipient_count or 0),
                "steps": step_total,
                "sent": sent,
                "open_rate": _rate(opened, sent),
                "click_rate": _rate(clicked, sent),
                "reply_rate": _rate(replied, sent),
                "apply_rate": _rate(applied, sent),
                "bounce_rate": _rate(bounced, sent),
                "last_activity": timezone.localtime(metrics.get("last_event_at") or campaign.updated_at),
            }
        )

    rows.sort(key=lambda item: (item["sent"], item["reply_rate"], item["open_rate"]), reverse=True)

    status_breakdown = {
        "running": sum(1 for c in campaigns if c.status == EmailSequenceCampaign.STATUS_RUNNING),
        "scheduled": sum(1 for c in campaigns if c.status == EmailSequenceCampaign.STATUS_SCHEDULED),
        "paused": sum(1 for c in campaigns if c.status == EmailSequenceCampaign.STATUS_PAUSED),
        "draft": sum(1 for c in campaigns if c.status == EmailSequenceCampaign.STATUS_DRAFT),
        "completed": sum(1 for c in campaigns if c.status == EmailSequenceCampaign.STATUS_COMPLETED),
    }

    # Last 14 days trend for key engagement events.
    today = timezone.localdate()
    start_date = today - timedelta(days=13)
    trend_seed = {}
    for offset in range(14):
        day = start_date + timedelta(days=offset)
        trend_seed[day.isoformat()] = {
            "date": day.strftime("%b %d"),
            "sent": 0,
            "opened": 0,
            "clicked": 0,
            "replied": 0,
        }
    trend_rows = (
        EmailSequenceEvent.objects.filter(
            campaign__is_automation=False,
            event_time__date__gte=start_date,
            event_type__in=[
                EmailSequenceEvent.TYPE_SENT,
                EmailSequenceEvent.TYPE_OPENED,
                EmailSequenceEvent.TYPE_CLICKED,
                EmailSequenceEvent.TYPE_REPLIED,
            ],
        )
        .values("event_time__date", "event_type")
        .annotate(total=Count("id"))
    )
    for row in trend_rows:
        day = row.get("event_time__date")
        key = day.isoformat() if day else ""
        bucket = trend_seed.get(key)
        if not bucket:
            continue
        event_type = row.get("event_type")
        total = int(row.get("total") or 0)
        if event_type == EmailSequenceEvent.TYPE_SENT:
            bucket["sent"] += total
        elif event_type == EmailSequenceEvent.TYPE_OPENED:
            bucket["opened"] += total
        elif event_type == EmailSequenceEvent.TYPE_CLICKED:
            bucket["clicked"] += total
        elif event_type == EmailSequenceEvent.TYPE_REPLIED:
            bucket["replied"] += total

    trend = list(trend_seed.values())
    trend_peak = max(
        [max(item["sent"], item["opened"], item["clicked"], item["replied"]) for item in trend] or [0]
    )
    trend_peak = max(trend_peak, 1)

    context = {
        "current_view": "analytics",
        "metrics": {
            "total_sequences": len(campaigns),
            "active_sequences": status_breakdown["running"] + status_breakdown["scheduled"],
            "total_recipients": total_recipients,
            "sent": total_sent,
            "open_rate": _rate(event_totals["opened"], total_sent),
            "click_rate": _rate(event_totals["clicked"], total_sent),
            "reply_rate": _rate(event_totals["replied"], total_sent),
            "apply_rate": _rate(event_totals["applied"], total_sent),
            "bounce_rate": _rate(event_totals["bounced"], total_sent),
            "queue_pending": queue_pending,
            "queue_failed": queue_failed,
            "suppressed_recipients": suppressed_recipients,
        },
        "status_breakdown": status_breakdown,
        "trend": trend,
        "trend_peak": trend_peak,
        "rows": rows[:120],
    }
    return render(request, "sequence_analytics.html", context)


@_enforce_page_auth
def campaigns(request):
    return HttpResponseRedirect(reverse("home"))


@_enforce_page_auth
def campaigns_new(request):
    return HttpResponseRedirect(reverse("home"))


@_enforce_page_auth
def automations(request):
    automation_qs = (
        EmailSequenceCampaign.objects.annotate(
            recipient_count=Count("recipients"),
            sent_count=Count(
                "recipients",
                filter=Q(recipients__status=EmailSequenceRecipient.STATUS_SENT),
            ),
        )
        .filter(
            Q(is_automation=True)
            | Q(select_mode=EmailSequenceCampaign.SELECT_MODE_ALL)
            | Q(template_key__icontains="automation")
        )
        .order_by("-updated_at")[:120]
    )

    rows = []
    for automation in automation_qs:
        entered = automation.recipient_count or 0
        completed = automation.sent_count or 0
        processing = max(entered - completed, 0)
        pause_is_on = automation.status == EmailSequenceCampaign.STATUS_RUNNING
        rows.append(
            {
                "id": automation.id,
                "name": _clean_value(automation.sender_name) or f"Automation #{automation.id}",
                "trigger": (automation.trigger_type or "sequence_trigger").replace("_", " ").title(),
                "entered": entered,
                "processing": processing,
                "completed": completed,
                "status": automation.get_status_display(),
                "status_key": automation.status,
                "pause_run": "Pause" if pause_is_on else "Run",
                "pause_is_on": pause_is_on,
            }
        )

    context = {
        "current_view": "automations",
        "rows": rows,
        "automation_count": len(rows),
    }
    return render(request, "automations.html", context)


def _automation_trigger_choices():
    return [
        {"value": "user_signup", "label": "User Signup", "hint": "Starts when a new user signs up."},
        {"value": "profile_completed", "label": "Profile Completed", "hint": "Starts when a user completes profile setup."},
        {"value": "job_posted", "label": "Job Posted", "hint": "Starts when an employer publishes a new job."},
        {"value": "application_started", "label": "Application Started", "hint": "Starts when a candidate begins an application."},
        {"value": "application_dropped", "label": "Application Dropped", "hint": "Starts when an application is started but not submitted."},
        {"value": "demo_requested", "label": "Demo Requested", "hint": "Starts when a lead asks for a product demo."},
        {"value": "contact_added", "label": "Contact Added", "hint": "Starts when a contact is added to audience."},
        {"value": "manual_start", "label": "Manual Start", "hint": "Starts when the team manually activates this automation."},
    ]


def _automation_trigger_values():
    return {item["value"] for item in _automation_trigger_choices()}


def _default_falayn_automation_steps():
    return [
        {
            "delay_days": 0,
            "subject": "Welcome to Falayn, [First Name] - let's activate your hiring workflow",
            "body_html": "<p>Hi [First Name],</p><p>Great to have you on Falayn. Complete your first setup and let our AI shortlist top matches automatically.</p><p>Need help? Reply and our team will guide you.</p>",
        },
        {
            "delay_days": 2,
            "subject": "How teams reduce hiring turnaround with Falayn",
            "body_html": "<p>Hi [First Name],</p><p>Teams on Falayn speed up screening by using AI match scoring and workflow automation. If you share your current hiring goal, we can suggest an optimized flow.</p>",
        },
        {
            "delay_days": 3,
            "subject": "Quick win: publish one role and get ranked candidates",
            "body_html": "<p>Hi [First Name],</p><p>A fast next step is publishing one open role. Falayn will rank and prioritize relevant candidates so your team can focus on the best fits first.</p>",
        },
        {
            "delay_days": 4,
            "subject": "Final follow-up: want a 15-minute optimization review?",
            "body_html": "<p>Hi [First Name],</p><p>If useful, we can run a short session to optimize your outreach, filtering rules, and conversion flow. Reply with a convenient time and we will set it up.</p>",
        },
    ]


def _suggest_automation_touches(goal, audience, trigger_type, max_steps):
    text = (goal or "").strip().lower()
    word_count = len([part for part in text.split() if part])

    score = 0
    if word_count >= 8:
        score += 1
    if word_count >= 16:
        score += 1
    if audience in {"both", "employer"}:
        score += 1
    if any(token in text for token in ["onboard", "activation", "funnel", "pipeline", "convert", "re-engage"]):
        score += 1
    if trigger_type in {"application_dropped", "demo_requested", "job_posted"}:
        score += 1

    suggested = 6 + min(score, 4)
    suggested = max(4, suggested)
    return min(suggested, max_steps)


@require_POST
@_enforce_write_auth
def automation_api_update(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    campaign_id = payload.get("campaign_id")
    if not campaign_id:
        return JsonResponse({"ok": False, "message": "Missing automation id."}, status=400)

    try:
        campaign_id = int(campaign_id)
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "message": "Invalid automation id."}, status=400)

    # Allow editing any sequence campaign id; the builder UI uses EmailSequenceCampaign as its backing store.
    campaign = EmailSequenceCampaign.objects.filter(id=campaign_id).first()
    if not campaign:
        return JsonResponse({"ok": False, "message": "Automation not found."}, status=404)

    action = _clean_value(payload.get("action")).lower()
    if action not in {"save_delay", "save_draft", "activate", "set_trigger", "save_steps", "save_settings"}:
        return JsonResponse({"ok": False, "message": "Invalid action."}, status=400)

    if action == "save_delay":
        delay_days = payload.get("delay_days")
        step_number = payload.get("step_number", 2)
        try:
            delay_days = int(delay_days)
        except (TypeError, ValueError):
            return JsonResponse({"ok": False, "message": "Delay must be a number of days."}, status=400)
        try:
            step_number = int(step_number)
        except (TypeError, ValueError):
            return JsonResponse({"ok": False, "message": "Invalid step number."}, status=400)
        if step_number <= 1:
            return JsonResponse({"ok": False, "message": "Delay is only supported from step 2 onward."}, status=400)
        delay_days = max(delay_days, 0)

        step_obj = EmailSequenceStep.objects.filter(campaign=campaign, step_number=step_number).first()
        if not step_obj:
            return JsonResponse({"ok": False, "message": f"Step {step_number} does not exist."}, status=404)
        step_obj.delay_days = delay_days
        step_obj.save(update_fields=["delay_days"])

        return JsonResponse({"ok": True, "delay_days": delay_days, "step_number": step_number})

    if action == "save_steps":
        steps = payload.get("steps")
        if not isinstance(steps, list) or not steps:
            return JsonResponse({"ok": False, "message": "Missing steps."}, status=400)

        max_steps = max(int(getattr(settings, "AUTOMATION_MAX_TOUCHES", 12)), 2)
        cleaned_steps = []
        for idx, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                continue
            step_number = step.get("step_number", idx)
            try:
                step_number = int(step_number)
            except (TypeError, ValueError):
                continue
            if step_number != idx:
                step_number = idx
            if step_number <= 0 or step_number > max_steps:
                continue

            subject = _clean_value(step.get("subject"))
            body_html = _clean_value(step.get("body_html"))
            if not subject or not body_html:
                continue

            delay_days = step.get("delay_days", 0)
            try:
                delay_days = max(int(delay_days), 0)
            except (TypeError, ValueError):
                delay_days = 0
            if step_number == 1:
                delay_days = 0

            cleaned_steps.append(
                {
                    "step_number": step_number,
                    "subject": subject,
                    "body_html": body_html,
                    "delay_days": delay_days,
                }
            )

        if not cleaned_steps:
            return JsonResponse({"ok": False, "message": "No valid steps to save."}, status=400)

        # Guard against accidental destructive saves: this endpoint replaces all
        # campaign steps not present in the payload, so require a contiguous full set.
        numbers = [item["step_number"] for item in cleaned_steps]
        unique_numbers = sorted(set(numbers))
        if len(unique_numbers) != len(numbers):
            return JsonResponse({"ok": False, "message": "Duplicate step_number values are not allowed."}, status=400)
        expected_numbers = list(range(1, len(unique_numbers) + 1))
        if unique_numbers != expected_numbers:
            return JsonResponse(
                {
                    "ok": False,
                    "message": "Steps must be contiguous and start at 1 (1,2,3...). Send the full ordered list.",
                },
                status=400,
            )

        saved_numbers = []
        updated = 0
        created = 0
        with transaction.atomic():
            for step in cleaned_steps:
                step_obj = EmailSequenceStep.objects.filter(
                    campaign=campaign,
                    step_number=step["step_number"],
                ).first()
                if not step_obj:
                    EmailSequenceStep.objects.create(
                        campaign=campaign,
                        step_number=step["step_number"],
                        delay_days=step["delay_days"],
                        subject=step["subject"],
                        body_html=step["body_html"],
                    )
                    created += 1
                else:
                    step_obj.subject = step["subject"]
                    step_obj.body_html = step["body_html"]
                    step_obj.delay_days = step["delay_days"]
                    step_obj.save(update_fields=["subject", "body_html", "delay_days"])
                    updated += 1
                saved_numbers.append(step["step_number"])

            EmailSequenceStep.objects.filter(campaign=campaign).exclude(step_number__in=saved_numbers).delete()

        return JsonResponse({"ok": True, "updated": updated, "created": created, "steps_count": len(saved_numbers)})

    if action == "save_draft":
        campaign.status = EmailSequenceCampaign.STATUS_DRAFT
        campaign.save(update_fields=["status", "updated_at"])
        return JsonResponse({"ok": True, "status": campaign.status, "status_label": campaign.get_status_display()})

    if action == "set_trigger":
        trigger_type = _clean_value(payload.get("trigger_type")).lower()
        if trigger_type not in _automation_trigger_values():
            return JsonResponse({"ok": False, "message": "Invalid trigger type."}, status=400)
        campaign.trigger_type = trigger_type
        campaign.is_automation = True
        campaign.save(update_fields=["trigger_type", "is_automation", "updated_at"])
        return JsonResponse({"ok": True, "trigger_type": campaign.trigger_type})

    if action == "save_settings":
        stop_on_reply = bool(payload.get("stop_on_reply", True))
        stop_on_open = bool(payload.get("stop_on_open", False))
        stop_on_click = bool(payload.get("stop_on_click", False))
        send_window_start = _clean_value(payload.get("send_window_start")) or "09:00"
        send_window_end = _clean_value(payload.get("send_window_end")) or "18:00"
        send_timezone = _clean_value(payload.get("send_timezone")) or "Asia/Kolkata"

        if not _is_hhmm(send_window_start) or not _is_hhmm(send_window_end):
            return JsonResponse({"ok": False, "message": "Send window must be in HH:MM format."}, status=400)

        try:
            ZoneInfo(send_timezone)
        except Exception:
            return JsonResponse({"ok": False, "message": "Invalid timezone."}, status=400)

        campaign.stop_on_reply = stop_on_reply
        campaign.stop_on_open = stop_on_open
        campaign.stop_on_click = stop_on_click
        campaign.send_window_start = send_window_start
        campaign.send_window_end = send_window_end
        campaign.send_timezone = send_timezone
        campaign.save(
            update_fields=[
                "stop_on_reply",
                "stop_on_open",
                "stop_on_click",
                "send_window_start",
                "send_window_end",
                "send_timezone",
                "updated_at",
            ]
        )
        return JsonResponse(
            {
                "ok": True,
                "settings": {
                    "stop_on_reply": campaign.stop_on_reply,
                    "stop_on_open": campaign.stop_on_open,
                    "stop_on_click": campaign.stop_on_click,
                    "send_window_start": campaign.send_window_start,
                    "send_window_end": campaign.send_window_end,
                    "send_timezone": campaign.send_timezone,
                },
            }
        )

    # activate
    campaign.is_automation = True
    campaign.status = EmailSequenceCampaign.STATUS_RUNNING
    campaign.save(update_fields=["status", "is_automation", "updated_at"])
    _ensure_campaign_recipients(campaign)
    return JsonResponse({"ok": True, "status": campaign.status, "status_label": campaign.get_status_display()})


@require_POST
@_enforce_write_auth
def automation_api_ai(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    campaign_id = payload.get("campaign_id")
    if not campaign_id:
        return JsonResponse({"ok": False, "message": "Missing automation id."}, status=400)
    try:
        campaign_id = int(campaign_id)
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "message": "Invalid automation id."}, status=400)

    campaign = EmailSequenceCampaign.objects.filter(id=campaign_id).first()
    if not campaign:
        return JsonResponse({"ok": False, "message": "Automation not found."}, status=404)

    goal = _clean_value(payload.get("goal"))
    if not goal:
        return JsonResponse({"ok": False, "message": "Add a short goal first (what should this automation do?)."}, status=400)

    audience = _clean_value(payload.get("audience")).lower() or "both"
    if audience not in {"candidate", "employer", "both"}:
        return JsonResponse({"ok": False, "message": "Invalid audience type."}, status=400)

    max_steps = max(int(getattr(settings, "AUTOMATION_MAX_TOUCHES", 12)), 2)
    touches_raw = payload.get("touches", "auto")
    touches_mode = "manual"
    if isinstance(touches_raw, str) and touches_raw.strip().lower() == "auto":
        touches_mode = "auto"
        desired_touches = _suggest_automation_touches(goal, audience, trigger_type, max_steps)
    else:
        try:
            desired_touches = int(touches_raw)
        except (TypeError, ValueError):
            desired_touches = 8
        desired_touches = max(2, min(desired_touches, max_steps))

    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return JsonResponse(
            {"ok": False, "message": "Missing OPENAI_API_KEY in your environment."},
            status=400,
        )

    model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini").strip() or "gpt-4.1-mini"
    trigger_type = getattr(campaign, "trigger_type", "user_signup") or "user_signup"

    prompt = (
        "You are an email automation assistant for Falayn, an AI-powered job portal for employers and candidates.\n"
        f"Trigger: {trigger_type}\n"
        f"Audience: {audience}\n"
        f"Goal: {goal}\n"
        f"Touches requested: {desired_touches}\n\n"
        "Create a high-quality sequence for product onboarding and activation, not beginner copy.\n"
        "Use clear progression across emails: value, proof, CTA, objection handling, and closing.\n"
        "Use placeholders like [First Name], [Company], [Role] when useful.\n"
        "Rules:\n"
        "- Return exactly the requested number of steps.\n"
        "- step_number starts at 1 and increments by 1.\n"
        "- step 1 delay_days must be 0.\n"
        "- step 2+ delay_days should usually be 1 to 4.\n"
        "- Keep body_html concise, professional, and HTML-safe.\n\n"
        "Return ONLY valid JSON with this exact shape:\n"
        "{\n"
        '  "steps": [\n'
        '    {"step_number": 1, "subject": "...", "body_html": "<p>...</p>", "delay_days": 0}\n'
        "  ],\n"
        '  "recommended_delay_days": 2\n'
        "}"
    )

    try:
        response_text = _openai_responses_text(api_key, model, prompt)
        generated = json.loads(response_text)
    except Exception:
        return JsonResponse(
            {"ok": False, "message": "AI generation failed. Check your OPENAI_API_KEY and internet connection."},
            status=500,
        )

    steps = generated.get("steps")
    if not isinstance(steps, list) or len(steps) < 2:
        return JsonResponse({"ok": False, "message": "AI response was not in the expected format."}, status=500)

    # Normalize output.
    normalized = []
    for idx, step in enumerate(steps[:desired_touches], start=1):
        if not isinstance(step, dict):
            continue
        step_number = idx
        subject = _clean_value(step.get("subject"))
        body_html = _clean_value(step.get("body_html"))
        try:
            delay_days = max(int(step.get("delay_days", 0)), 0)
        except (TypeError, ValueError):
            delay_days = 0
        if step_number == 1:
            delay_days = 0
        elif delay_days == 0:
            delay_days = 2
        if not subject or not body_html:
            continue
        normalized.append(
            {
                "step_number": step_number,
                "subject": subject,
                "body_html": body_html,
                "delay_days": delay_days,
            }
        )

    if len(normalized) < 2:
        return JsonResponse({"ok": False, "message": "AI response did not include enough usable steps."}, status=500)

    while len(normalized) < desired_touches:
        next_number = len(normalized) + 1
        normalized.append(
            {
                "step_number": next_number,
                "subject": f"Falayn follow-up {next_number}",
                "body_html": "<p>Hi [First Name], sharing another update from Falayn to help you reach your goal faster.</p>",
                "delay_days": 2 if next_number > 1 else 0,
            }
        )

    rec_delay = generated.get("recommended_delay_days", None)
    try:
        rec_delay = max(int(rec_delay), 0) if rec_delay is not None else None
    except (TypeError, ValueError):
        rec_delay = None

    return JsonResponse(
        {
            "ok": True,
            "steps": normalized,
            "recommended_delay_days": rec_delay,
            "touches_used": len(normalized),
            "touches_mode": touches_mode,
        }
    )


@require_POST
@_enforce_write_auth
def automation_api_tick(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        payload = {}

    campaign_id = payload.get("campaign_id")
    _activate_due_campaigns(is_automation=True)
    campaigns = EmailSequenceCampaign.objects.filter(
        is_automation=True,
        status=EmailSequenceCampaign.STATUS_RUNNING,
    ).order_by("-updated_at")
    if campaign_id:
        try:
            campaign_id = int(campaign_id)
        except (TypeError, ValueError):
            return JsonResponse({"ok": False, "message": "Invalid automation id."}, status=400)
        campaigns = campaigns.filter(id=campaign_id)

    total_sent = 0
    total_skipped = 0
    for campaign in campaigns[:20]:
        sent, skipped, _error = _tick_sequence_campaign(campaign)
        total_sent += sent
        total_skipped += skipped

    return JsonResponse({"ok": True, "sent": total_sent, "skipped": total_skipped})


@require_POST
@_enforce_write_auth
def sequence_api_tick(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        payload = {}

    campaign_id = payload.get("campaign_id")
    _activate_due_campaigns(is_automation=False)
    campaigns = EmailSequenceCampaign.objects.filter(
        is_automation=False,
        status=EmailSequenceCampaign.STATUS_RUNNING,
    ).order_by("-updated_at")

    if campaign_id:
        try:
            campaign_id = int(campaign_id)
        except (TypeError, ValueError):
            return JsonResponse({"ok": False, "message": "Invalid sequence campaign id."}, status=400)
        campaigns = campaigns.filter(id=campaign_id)

    total_sent = 0
    total_skipped = 0
    for campaign in campaigns[:20]:
        sent, skipped, _error = _tick_sequence_campaign(campaign)
        total_sent += sent
        total_skipped += skipped

    return JsonResponse({"ok": True, "sent": total_sent, "skipped": total_skipped})


@require_POST
@_enforce_write_auth
def sequence_campaign_action(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    try:
        campaign_id = int(payload.get("campaign_id"))
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "message": "Invalid sequence campaign id."}, status=400)

    action = _clean_value(payload.get("action")).lower()
    if action not in {"pause", "run", "restart"}:
        return JsonResponse({"ok": False, "message": "Invalid action."}, status=400)

    campaign = EmailSequenceCampaign.objects.filter(
        id=campaign_id,
        is_automation=False,
    ).first()
    if not campaign:
        return JsonResponse({"ok": False, "message": "Sequence campaign not found."}, status=404)

    try:
        if action == "pause":
            if campaign.status != EmailSequenceCampaign.STATUS_RUNNING:
                return JsonResponse({"ok": False, "message": "Only running sequences can be paused."}, status=400)
            campaign.status = EmailSequenceCampaign.STATUS_PAUSED
            campaign.save(update_fields=["status", "updated_at"])
            return JsonResponse(
                {
                    "ok": True,
                    "message": "Sequence paused.",
                    "campaign_id": campaign.id,
                    "status": campaign.status,
                }
            )

        if campaign.status not in {EmailSequenceCampaign.STATUS_PAUSED, EmailSequenceCampaign.STATUS_SCHEDULED}:
            return JsonResponse({"ok": False, "message": "Only paused or scheduled sequences can be run."}, status=400)

        now = timezone.now()
        was_scheduled = campaign.status == EmailSequenceCampaign.STATUS_SCHEDULED
        scheduled_due = campaign.scheduled_at
        campaign.status = EmailSequenceCampaign.STATUS_RUNNING
        campaign.schedule_type = EmailSequenceCampaign.SCHEDULE_NOW
        campaign.scheduled_at = None
        campaign.save(update_fields=["status", "schedule_type", "scheduled_at", "updated_at"])

        if was_scheduled:
            # Start the initial scheduled queue now, while preserving any future delay queue items.
            due_filter = {"due_at__lte": scheduled_due} if scheduled_due else {}
            next_send_filter = {"next_send_at__lte": scheduled_due} if scheduled_due else {}
            EmailSequenceRecipient.objects.filter(
                campaign=campaign,
                status=EmailSequenceRecipient.STATUS_PENDING,
                **next_send_filter,
            ).update(next_send_at=now, updated_at=now)
            EmailSequenceQueue.objects.filter(
                campaign=campaign,
                status=EmailSequenceQueue.STATUS_PENDING,
                **due_filter,
            ).update(due_at=now, updated_at=now)

        sent_now, skipped, tick_error = _tick_sequence_campaign(campaign, ignore_window=True)
        return JsonResponse(
            {
                "ok": True,
                "message": tick_error or "Sequence running.",
                "campaign_id": campaign.id,
                "status": campaign.status,
                "sent_now": sent_now,
                "suppressed_or_skipped": skipped,
                "tick_error": tick_error,
            }
        )
    except Exception as error:
        return JsonResponse(
            {
                "ok": False,
                "message": f"Sequence action failed: {_clean_value(str(error)) or 'unknown error'}",
            },
            status=500,
        )


@require_POST
@_enforce_write_auth
def delete_sequences(request):
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "message": "Invalid request payload."}, status=400)

    ids = payload.get("ids")
    if not isinstance(ids, list) or not ids:
        return JsonResponse({"ok": False, "message": "No sequences selected."}, status=400)

    valid_ids = [int(sequence_id) for sequence_id in ids if str(sequence_id).isdigit()]
    if not valid_ids:
        return JsonResponse({"ok": False, "message": "No valid sequence ids provided."}, status=400)

    campaigns_qs = EmailSequenceCampaign.objects.filter(
        id__in=valid_ids,
        is_automation=False,
    )
    deleted_campaigns = campaigns_qs.count()
    campaigns_qs.delete()
    return JsonResponse(
        {
            "ok": True,
            "message": f"Deleted {deleted_campaigns} sequence(s).",
            "deleted": deleted_campaigns,
        }
    )


@ensure_csrf_cookie
@_enforce_page_auth
def automations_new(request):
    campaign_param = _clean_value(request.GET.get("campaign"))
    create_new = _clean_value(request.GET.get("create")).lower() in {"1", "true", "yes"}
    automation_qs = EmailSequenceCampaign.objects.filter(is_automation=True).order_by("-updated_at")

    if create_new:
        campaign = _create_default_automation_campaign()
        payload = _automation_payload_for_campaign(campaign)
        context = {
            "current_view": "automations",
            "minimal_layout": True,
            "automation_payload": payload,
        }
        return render(request, "automations_new.html", context)

    campaign = None
    if campaign_param:
        try:
            campaign_id = int(campaign_param)
        except ValueError:
            campaign_id = None
        if campaign_id:
            campaign = automation_qs.filter(id=campaign_id).first()

    if not campaign:
        campaign = automation_qs.first()

    # If the DB is empty, create a starter automation so the builder always works.
    if not campaign:
        campaign = _create_default_automation_campaign()

    payload = _automation_payload_for_campaign(campaign)

    context = {
        "current_view": "automations",
        "minimal_layout": True,
        "automation_payload": payload,
    }
    return render(request, "automations_new.html", context)


def _automation_payload_for_campaign(campaign):
    trigger_options = _automation_trigger_choices()
    max_touches = max(int(getattr(settings, "AUTOMATION_MAX_TOUCHES", 12)), 2)
    if not campaign:
        return {
            "campaign_id": None,
            "delay_days": 2,
            "status": "",
            "title": "Create New Automation",
            "trigger_type": "user_signup",
            "trigger_options": trigger_options,
            "stop_on_reply": True,
            "stop_on_open": False,
            "stop_on_click": False,
            "send_window_start": "09:00",
            "send_window_end": "18:00",
            "send_timezone": "Asia/Kolkata",
            "steps": [],
            "max_touches": max_touches,
        }
    steps = list(campaign.steps.order_by("step_number"))
    step2 = next((step for step in steps if step.step_number == 2), None)
    return {
        "campaign_id": campaign.id,
        "delay_days": step2.delay_days if step2 else 2,
        "status": campaign.status,
        "title": f"Automation #{campaign.id}",
        "trigger_type": getattr(campaign, "trigger_type", "user_signup") or "user_signup",
        "trigger_options": trigger_options,
        "stop_on_reply": bool(getattr(campaign, "stop_on_reply", True)),
        "stop_on_open": bool(getattr(campaign, "stop_on_open", False)),
        "stop_on_click": bool(getattr(campaign, "stop_on_click", False)),
        "send_window_start": _clean_value(getattr(campaign, "send_window_start", "09:00")) or "09:00",
        "send_window_end": _clean_value(getattr(campaign, "send_window_end", "18:00")) or "18:00",
        "send_timezone": _clean_value(getattr(campaign, "send_timezone", "Asia/Kolkata")) or "Asia/Kolkata",
        "steps": [
            {
                "step_number": step.step_number,
                "subject": step.subject,
                "body_html": step.body_html,
                "delay_days": step.delay_days,
            }
            for step in steps
        ],
        "max_touches": max_touches,
    }


def _create_default_automation_campaign():
    sender_email = getattr(settings, "DEFAULT_FROM_EMAIL", "") or getattr(settings, "EMAIL_HOST_USER", "") or "hello@falayn.com"
    with transaction.atomic():
        campaign = EmailSequenceCampaign.objects.create(
            template_key="automation",
            sender_name="Falayn Team",
            sender_email=sender_email,
            schedule_type=EmailSequenceCampaign.SCHEDULE_NOW,
            daily_limit=120,
            include_unsubscribe=True,
            select_mode=EmailSequenceCampaign.SELECT_MODE_ALL,
            status=EmailSequenceCampaign.STATUS_DRAFT,
            is_automation=True,
            trigger_type="profile_completed",
            stop_on_reply=True,
            stop_on_open=False,
            stop_on_click=False,
            send_window_start="09:00",
            send_window_end="18:00",
            send_timezone="Asia/Kolkata",
        )
        for idx, step in enumerate(_default_falayn_automation_steps(), start=1):
            EmailSequenceStep.objects.create(
                campaign=campaign,
                step_number=idx,
                delay_days=step["delay_days"],
                subject=step["subject"],
                body_html=step["body_html"],
            )
    return campaign


def _ensure_campaign_recipients(campaign):
    contacts = list(Contact.objects.all().order_by("id"))
    if not contacts:
        return

    existing = set(EmailSequenceRecipient.objects.filter(campaign=campaign).values_list("contact_id", flat=True))
    to_create = []
    for contact in contacts:
        if contact.id in existing:
            continue
        suppressed_reason = ""
        status = EmailSequenceRecipient.STATUS_PENDING
        if contact.is_unsubscribed:
            suppressed_reason = "unsubscribed"
            status = EmailSequenceRecipient.STATUS_SUPPRESSED
        elif contact.is_bounced:
            suppressed_reason = "bounced"
            status = EmailSequenceRecipient.STATUS_SUPPRESSED
        to_create.append(
            EmailSequenceRecipient(
                campaign=campaign,
                contact=contact,
                status=status,
                suppression_reason=suppressed_reason,
                current_step=0,
                next_send_at=timezone.now() if status == EmailSequenceRecipient.STATUS_PENDING else None,
                last_sent_at=None,
            )
        )
    if to_create:
        EmailSequenceRecipient.objects.bulk_create(to_create, ignore_conflicts=True)


def _activate_due_campaigns(is_automation):
    now = timezone.now()
    due_campaigns = EmailSequenceCampaign.objects.filter(
        is_automation=is_automation,
        status=EmailSequenceCampaign.STATUS_SCHEDULED,
        scheduled_at__isnull=False,
        scheduled_at__lte=now,
    )
    for campaign in due_campaigns:
        campaign.status = EmailSequenceCampaign.STATUS_RUNNING
        campaign.save(update_fields=["status", "updated_at"])


def _tick_campaign(campaign, ignore_window=False):
    if not _smtp_sequence_ready():
        return 0, 0, _delivery_not_ready_message()

    now = timezone.now()
    if not ignore_window and not _campaign_send_window_is_open(campaign, now):
        return 0, 0, ""

    today = timezone.localdate()
    remaining = None
    if int(getattr(campaign, "daily_limit", 0) or 0) > 0:
        already_sent_today = OutboundEmail.objects.filter(
            campaign=campaign,
            status=OutboundEmail.STATUS_SENT,
            sent_at__date=today,
        ).count()
        remaining = max((campaign.daily_limit or 0) - already_sent_today, 0)
        if remaining <= 0:
            return 0, 0, ""

    steps_by_number = {s.step_number: s for s in campaign.steps.all()}
    max_step = max(steps_by_number.keys(), default=0)
    if max_step <= 0:
        return 0, 0, ""

    recipients = (
        campaign.recipients.filter(status=EmailSequenceRecipient.STATUS_PENDING)
        .filter(Q(next_send_at__isnull=True) | Q(next_send_at__lte=now))
        .select_related("contact")
        .order_by("id")[:500]
    )

    sent = 0
    skipped = 0
    first_send_error = ""
    from_email = _resolve_campaign_from_email(campaign)

    for recipient in recipients:
        if remaining is not None and sent >= remaining:
            break

        if campaign.stop_on_reply and recipient.has_replied:
            recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
            recipient.suppression_reason = "replied"
            recipient.next_send_at = None
            recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
            continue
        if campaign.stop_on_open and recipient.has_opened:
            recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
            recipient.suppression_reason = "opened"
            recipient.next_send_at = None
            recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
            continue
        if campaign.stop_on_click and recipient.has_clicked:
            recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
            recipient.suppression_reason = "clicked"
            recipient.next_send_at = None
            recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
            continue
        if _suppress_recipient_if_needed(recipient):
            skipped += 1
            continue

        next_step_number = (recipient.current_step or 0) + 1
        step = steps_by_number.get(next_step_number)
        if not step:
            recipient.status = EmailSequenceRecipient.STATUS_SENT
            recipient.save(update_fields=["status", "updated_at"])
            continue

        contact = recipient.contact
        unsubscribe_url = _build_unsubscribe_url_for_email(contact.email)
        subscribe_url = _build_subscribe_url_for_email(contact.email)
        personalized_body = _personalize_html(step.body_html, contact)
        base_html = _append_unsubscribe_footer(personalized_body, unsubscribe_url, subscribe_url)
        outbound = OutboundEmail.objects.create(
            to_emails=contact.email,
            subject=_personalize_html(step.subject, contact),
            body_html=base_html,
            status=OutboundEmail.STATUS_DRAFT,
            campaign=campaign,
            recipient=recipient,
            step_number=next_step_number,
        )
        body_html = _apply_tracking(base_html, outbound.id)
        body_text = _strip_html_text(base_html)
        subject = outbound.subject
        reply_to = _resolve_campaign_reply_to(campaign)

        try:
            _send_email_message(
                subject=subject,
                body_text=body_text,
                body_html=body_html,
                from_email=from_email,
                to=[contact.email],
                reply_to=reply_to,
                headers=_build_message_headers(unsubscribe_url=unsubscribe_url, is_sequence=True),
            )
        except Exception as error:
            outbound.status = OutboundEmail.STATUS_DRAFT
            outbound.save(update_fields=["status", "updated_at"])
            if not first_send_error:
                first_send_error = _smtp_error_message(error)
            skipped += 1
            continue

        outbound.body_html = body_html
        outbound.status = OutboundEmail.STATUS_SENT
        outbound.sent_at = timezone.now()
        outbound.save(update_fields=["body_html", "status", "sent_at", "updated_at"])
        _log_sequence_event(
            campaign=campaign,
            recipient=recipient,
            outbound_email=outbound,
            event_type=EmailSequenceEvent.TYPE_SENT,
            step_number=next_step_number,
            metadata={},
        )

        recipient.current_step = next_step_number
        recipient.last_sent_at = now
        if next_step_number >= max_step:
            recipient.status = EmailSequenceRecipient.STATUS_SENT
            recipient.next_send_at = None
        else:
            next_step = steps_by_number.get(next_step_number + 1)
            delay_days = next_step.delay_days if next_step else 0
            recipient.next_send_at = now + timedelta(days=delay_days)
        recipient.save(update_fields=["status", "current_step", "next_send_at", "last_sent_at", "updated_at"])
        sent += 1

    has_pending = campaign.recipients.filter(status=EmailSequenceRecipient.STATUS_PENDING).exists()
    if not has_pending and campaign.status != EmailSequenceCampaign.STATUS_COMPLETED:
        campaign.status = EmailSequenceCampaign.STATUS_COMPLETED
        campaign.save(update_fields=["status", "updated_at"])

    return sent, skipped, first_send_error


def _to_timedelta(value, unit):
    amount = max(int(value or 0), 0)
    unit_norm = _clean_value(unit).lower() or "days"
    if unit_norm in {"minute", "minutes"}:
        return timedelta(minutes=amount)
    if unit_norm in {"hour", "hours"}:
        return timedelta(hours=amount)
    if unit_norm in {"week", "weeks"}:
        return timedelta(weeks=amount)
    if unit_norm in {"month", "months"}:
        # For sequence timing we treat 1 month as 30 days.
        return timedelta(days=amount * 30)
    return timedelta(days=amount)


def _graph_delay_timedelta(node):
    unit = _clean_value(getattr(node, "delay_unit", "")).lower() or "days"
    value = max(int(getattr(node, "delay_value", 0) or 0), 0)
    if value <= 0:
        value = max(int(getattr(node, "delay_days", 0) or 0), 0)
    return _to_timedelta(value, unit)


def _apply_campaign_send_rules(campaign, due_at):
    result = due_at
    if not result:
        result = timezone.now()
    if campaign.weekdays_only:
        while result.weekday() >= 5:
            result += timedelta(days=1)
    # Preserve explicit times from delay/condition scheduling. Only snap to preferred
    # send time when the due timestamp is date-only (midnight).
    is_midnight = (
        int(getattr(result, "hour", 0) or 0) == 0
        and int(getattr(result, "minute", 0) or 0) == 0
        and int(getattr(result, "second", 0) or 0) == 0
        and int(getattr(result, "microsecond", 0) or 0) == 0
    )
    if is_midnight:
        hour = max(min(int(getattr(campaign, "preferred_send_hour", 10) or 10), 23), 0)
        minute = max(min(int(getattr(campaign, "preferred_send_minute", 0) or 0), 59), 0)
        result = result.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if campaign.weekdays_only:
        while result.weekday() >= 5:
            result += timedelta(days=1)
    return result


def _log_sequence_event(campaign, recipient, outbound_email, event_type, step_number=None, metadata=None):
    try:
        EmailSequenceEvent.objects.create(
            campaign=campaign,
            recipient=recipient,
            outbound_email=outbound_email,
            step_number=step_number,
            event_type=event_type,
            event_time=timezone.now(),
            metadata=metadata or {},
        )
    except Exception:
        return


def _outbound_variant_key(outbound_email):
    if not outbound_email:
        return ""
    sent_event = (
        EmailSequenceEvent.objects.filter(
            outbound_email=outbound_email,
            event_type=EmailSequenceEvent.TYPE_SENT,
        )
        .order_by("-id")
        .first()
    )
    if not sent_event:
        return ""
    return _clean_value((sent_event.metadata or {}).get("variant_key")).upper()


def _increment_variant_metric(campaign, step_number, variant_key, metric_field):
    if not campaign or not step_number or not variant_key:
        return
    variant = (
        EmailSequenceStepVariant.objects.select_related("step")
        .filter(
            step__campaign=campaign,
            step__step_number=step_number,
            variant_key=variant_key,
        )
        .first()
    )
    if not variant:
        return
    current_value = int(getattr(variant, metric_field, 0) or 0)
    setattr(variant, metric_field, current_value + 1)
    variant.save(update_fields=[metric_field, "updated_at"])
    _maybe_finalize_ab_winner(variant.step)


def _enqueue_queue_item(campaign, recipient, step_number, item_type, due_at, resend_attempt=0, variant_key="", metadata=None):
    return EmailSequenceQueue.objects.create(
        campaign=campaign,
        recipient=recipient,
        step_number=step_number,
        item_type=item_type,
        due_at=_apply_campaign_send_rules(campaign, due_at),
        status=EmailSequenceQueue.STATUS_PENDING,
        resend_attempt=max(int(resend_attempt or 0), 0),
        variant_key=(variant_key or "").upper(),
        metadata=metadata or {},
    )


def _recipient_condition_matches(recipient, step_number, condition_type):
    condition = (condition_type or EmailSequenceStep.CONDITION_ALWAYS).lower()
    if condition == EmailSequenceStep.CONDITION_ALWAYS:
        return True
    step_emails = OutboundEmail.objects.filter(recipient=recipient, step_number=step_number)
    if condition == EmailSequenceStep.CONDITION_OPENED:
        return step_emails.filter(opened_once=True).exists()
    if condition == EmailSequenceStep.CONDITION_NOT_OPENED:
        return not step_emails.filter(opened_once=True).exists()
    if condition == EmailSequenceStep.CONDITION_CLICKED:
        return step_emails.filter(clicked_once=True).exists()
    if condition == EmailSequenceStep.CONDITION_NOT_CLICKED:
        return not step_emails.filter(clicked_once=True).exists()
    if condition == EmailSequenceStep.CONDITION_REPLIED:
        return bool(recipient.has_replied)
    if condition == EmailSequenceStep.CONDITION_APPLIED:
        return bool(recipient.has_applied)
    return False


def _parse_uuid(value):
    text = _clean_value(value)
    if not text:
        return None
    try:
        return uuid.UUID(text)
    except (ValueError, TypeError, AttributeError):
        return None


def _graph_condition_matches(recipient, condition_type):
    condition = _clean_value(condition_type).lower() or SequenceNode.CONDITION_ALWAYS
    if condition == SequenceNode.CONDITION_ALWAYS:
        return True
    if condition == SequenceNode.CONDITION_OPENED:
        return bool(recipient.has_opened)
    if condition == SequenceNode.CONDITION_NOT_OPENED:
        return not bool(recipient.has_opened)
    if condition == SequenceNode.CONDITION_CLICKED:
        return bool(recipient.has_clicked)
    if condition == SequenceNode.CONDITION_NOT_CLICKED:
        return not bool(recipient.has_clicked)
    if condition == SequenceNode.CONDITION_SENT:
        return OutboundEmail.objects.filter(
            recipient=recipient,
            campaign=recipient.campaign,
            status=OutboundEmail.STATUS_SENT,
        ).exists()
    if condition == SequenceNode.CONDITION_NOT_SENT:
        return not OutboundEmail.objects.filter(
            recipient=recipient,
            campaign=recipient.campaign,
            status=OutboundEmail.STATUS_SENT,
        ).exists()
    if condition == SequenceNode.CONDITION_REPLIED:
        return bool(recipient.has_replied)
    if condition == SequenceNode.CONDITION_APPLIED:
        return bool(recipient.has_applied)
    return False


def _graph_enqueue_node(campaign, recipient, node, due_at, hop=1, metadata=None):
    item_type = EmailSequenceQueue.TYPE_SEND if node.node_type == SequenceNode.TYPE_EMAIL else EmailSequenceQueue.TYPE_EVALUATE
    normalized_metadata = dict(metadata or {})
    if not normalized_metadata:
        normalized_metadata = {
            "node_id": str(node.id),
            "hop": max(int(hop or 1), 1),
            "visits": {str(node.id): 1},
        }
    else:
        normalized_metadata["node_id"] = str(node.id)
        normalized_metadata["hop"] = max(int(normalized_metadata.get("hop") or hop or 1), 1)
    return _enqueue_queue_item(
        campaign=campaign,
        recipient=recipient,
        step_number=max(int(hop or 1), 1),
        item_type=item_type,
        due_at=due_at,
        metadata=normalized_metadata,
    )


def _graph_limits():
    max_hops = max(int(getattr(settings, "GRAPH_MAX_HOPS_PER_RECIPIENT", 250) or 250), 1)
    max_node_visits = max(int(getattr(settings, "GRAPH_MAX_NODE_VISITS_PER_NODE", 12) or 12), 1)
    return max_hops, max_node_visits


def _graph_next_metadata(queue_item, next_node_id):
    max_hops, max_node_visits = _graph_limits()
    current_meta = dict(queue_item.metadata or {})
    current_hop = max(int(current_meta.get("hop") or queue_item.step_number or 1), 1)
    next_hop = current_hop + 1
    if next_hop > max_hops:
        return None, "Graph hop safety limit reached."

    visits = current_meta.get("visits")
    if not isinstance(visits, dict):
        visits = {}
    next_visits = {}
    for key, value in visits.items():
        parsed_key = _parse_uuid(key)
        if not parsed_key:
            continue
        try:
            parsed_value = int(value)
        except (TypeError, ValueError):
            parsed_value = 0
        if parsed_value > 0:
            next_visits[str(parsed_key)] = parsed_value

    node_key = str(next_node_id)
    node_visit_count = int(next_visits.get(node_key, 0)) + 1
    if node_visit_count > max_node_visits:
        return None, "Graph node-visit safety limit reached."
    next_visits[node_key] = node_visit_count

    return {"node_id": node_key, "hop": next_hop, "visits": next_visits}, ""


def _claim_pending_queue_item(queue_item_id, now):
    """Atomically claim a pending queue row so only one worker can process it."""
    updated = EmailSequenceQueue.objects.filter(
        id=queue_item_id,
        status=EmailSequenceQueue.STATUS_PENDING,
    ).update(
        status=EmailSequenceQueue.STATUS_PROCESSING,
        updated_at=now,
    )
    return updated == 1


def _handle_queue_delivery_failure(queue_item, error, now):
    max_retries = max(int(getattr(settings, "DELIVERY_MAX_RETRIES", 3) or 3), 0)
    base_delay_seconds = max(int(getattr(settings, "DELIVERY_RETRY_DELAY_SECONDS", 120) or 120), 15)
    metadata = dict(queue_item.metadata or {})
    retry_count = max(int(metadata.get("delivery_retries", 0) or 0), 0)
    error_text = _smtp_error_message(error)

    if retry_count < max_retries:
        metadata["delivery_retries"] = retry_count + 1
        delay_seconds = base_delay_seconds * (2 ** retry_count)
        queue_item.status = EmailSequenceQueue.STATUS_PENDING
        queue_item.error_message = error_text[:255]
        queue_item.metadata = metadata
        queue_item.due_at = now + timedelta(seconds=delay_seconds)
        queue_item.save(update_fields=["status", "error_message", "metadata", "due_at", "updated_at"])
        return True, error_text

    queue_item.status = EmailSequenceQueue.STATUS_FAILED
    queue_item.error_message = error_text[:255]
    queue_item.save(update_fields=["status", "error_message", "updated_at"])
    return False, error_text


def _send_graph_email_node(campaign, recipient, node, now):
    contact = recipient.contact
    unsubscribe_url = _build_unsubscribe_url_for_email(contact.email)
    subscribe_url = _build_subscribe_url_for_email(contact.email)
    personalized_body = _personalize_html(node.body_html, contact)
    base_html = _append_unsubscribe_footer(personalized_body, unsubscribe_url, subscribe_url)
    subject = _personalize_html(node.subject, contact)
    outbound = OutboundEmail.objects.create(
        to_emails=contact.email,
        subject=subject,
        body_html=base_html,
        status=OutboundEmail.STATUS_DRAFT,
        campaign=campaign,
        recipient=recipient,
        step_number=max(int(recipient.current_step or 0) + 1, 1),
    )
    body_html = _apply_tracking(base_html, outbound.id)
    body_text = _strip_html_text(base_html)
    reply_to = _resolve_campaign_reply_to(campaign)
    _send_email_message(
        subject=subject,
        body_text=body_text,
        body_html=body_html,
        from_email=_resolve_campaign_from_email(campaign),
        to=[contact.email],
        reply_to=reply_to,
        headers=_build_message_headers(unsubscribe_url=unsubscribe_url, is_sequence=True),
    )

    outbound.body_html = body_html
    outbound.status = OutboundEmail.STATUS_SENT
    outbound.sent_at = timezone.now()
    outbound.save(update_fields=["body_html", "status", "sent_at", "updated_at"])
    recipient.current_step = max(int(recipient.current_step or 0) + 1, 1)
    recipient.current_node = node.id
    recipient.last_sent_at = now
    recipient.save(update_fields=["current_step", "current_node", "last_sent_at", "updated_at"])
    _log_sequence_event(
        campaign=campaign,
        recipient=recipient,
        outbound_email=outbound,
        event_type=EmailSequenceEvent.TYPE_SENT,
        step_number=recipient.current_step,
        metadata={"node_id": str(node.id)},
    )


def _process_graph_send_item(campaign, queue_item, now):
    if not _claim_pending_queue_item(queue_item.id, now):
        return 0, 0, ""
    queue_item.status = EmailSequenceQueue.STATUS_PROCESSING
    recipient = queue_item.recipient
    recipient.refresh_from_db()
    if not _smtp_sequence_ready():
        queue_item.status = EmailSequenceQueue.STATUS_FAILED
        queue_item.error_message = _delivery_not_ready_message()[:255]
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 1, _delivery_not_ready_message()

    node_id = _parse_uuid((queue_item.metadata or {}).get("node_id"))
    if not node_id:
        queue_item.status = EmailSequenceQueue.STATUS_SKIPPED
        queue_item.error_message = "Node id missing."
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 1, ""
    node = SequenceNode.objects.filter(campaign=campaign, id=node_id).first()
    if not node or node.node_type != SequenceNode.TYPE_EMAIL:
        queue_item.status = EmailSequenceQueue.STATUS_SKIPPED
        queue_item.error_message = "Email node not found."
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 1, ""

    if recipient.status != EmailSequenceRecipient.STATUS_PENDING:
        queue_item.status = EmailSequenceQueue.STATUS_SKIPPED
        queue_item.error_message = "Recipient not pending."
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 0, ""

    # Hard guard: never send before recipient's scheduled next_send_at.
    # This keeps delay/condition timing correct even if an early queue item appears.
    if recipient.next_send_at and now < recipient.next_send_at:
        queue_item.due_at = recipient.next_send_at
        queue_item.save(update_fields=["due_at", "updated_at"])
        return 0, 0, ""

    if campaign.stop_on_reply and recipient.has_replied:
        recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
        recipient.suppression_reason = "replied"
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
        queue_item.status = EmailSequenceQueue.STATUS_CANCELLED
        queue_item.save(update_fields=["status", "updated_at"])
        return 0, 1, ""
    if campaign.stop_on_open and recipient.has_opened:
        recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
        recipient.suppression_reason = "opened"
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
        queue_item.status = EmailSequenceQueue.STATUS_CANCELLED
        queue_item.save(update_fields=["status", "updated_at"])
        return 0, 1, ""
    if campaign.stop_on_click and recipient.has_clicked:
        recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
        recipient.suppression_reason = "clicked"
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
        queue_item.status = EmailSequenceQueue.STATUS_CANCELLED
        queue_item.save(update_fields=["status", "updated_at"])
        return 0, 1, ""
    if _suppress_recipient_if_needed(recipient):
        queue_item.status = EmailSequenceQueue.STATUS_CANCELLED
        queue_item.save(update_fields=["status", "updated_at"])
        return 0, 1, ""

    try:
        _send_graph_email_node(campaign, recipient, node, now)
    except Exception as error:
        _will_retry, error_text = _handle_queue_delivery_failure(queue_item, error, now)
        return 0, 1, error_text

    queue_item.status = EmailSequenceQueue.STATUS_SENT
    queue_item.error_message = ""
    queue_item.save(update_fields=["status", "error_message", "updated_at"])

    next_node_id = _parse_uuid(node.next_node)
    if not next_node_id:
        recipient.status = EmailSequenceRecipient.STATUS_SENT
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "next_send_at", "updated_at"])
        return 1, 0, ""

    next_node = SequenceNode.objects.filter(campaign=campaign, id=next_node_id).first()
    if not next_node:
        recipient.status = EmailSequenceRecipient.STATUS_SENT
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "next_send_at", "updated_at"])
        return 1, 1, ""

    hop = int((queue_item.metadata or {}).get("hop") or queue_item.step_number or 1) + 1
    next_meta, next_meta_error = _graph_next_metadata(queue_item, next_node.id)
    if next_meta is None:
        recipient.status = EmailSequenceRecipient.STATUS_SENT
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "next_send_at", "updated_at"])
        return 1, 1, next_meta_error
    due_at = now
    if next_node.node_type == SequenceNode.TYPE_DELAY:
        due_at = now + _graph_delay_timedelta(next_node)
    if next_node.node_type == SequenceNode.TYPE_CONDITION and _clean_value(next_node.condition_type).lower() in {
        SequenceNode.CONDITION_OPENED,
        SequenceNode.CONDITION_NOT_OPENED,
        SequenceNode.CONDITION_CLICKED,
        SequenceNode.CONDITION_NOT_CLICKED,
    }:
        next_meta["defer_until_next_tick"] = True
    _graph_enqueue_node(campaign, recipient, next_node, due_at, hop=hop, metadata=next_meta)
    recipient.next_send_at = _apply_campaign_send_rules(campaign, due_at)
    recipient.save(update_fields=["next_send_at", "updated_at"])
    return 1, 0, ""


def _process_graph_evaluate_item(campaign, queue_item, now):
    if not _claim_pending_queue_item(queue_item.id, now):
        return 0, 0, ""
    queue_item.status = EmailSequenceQueue.STATUS_PROCESSING
    recipient = queue_item.recipient
    recipient.refresh_from_db()
    node_id = _parse_uuid((queue_item.metadata or {}).get("node_id"))
    if not node_id:
        queue_item.status = EmailSequenceQueue.STATUS_SKIPPED
        queue_item.error_message = "Node id missing."
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 1, ""
    node = SequenceNode.objects.filter(campaign=campaign, id=node_id).first()
    if not node:
        queue_item.status = EmailSequenceQueue.STATUS_SKIPPED
        queue_item.error_message = "Node not found."
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 1, ""

    next_node = None
    due_at = now
    if node.node_type == SequenceNode.TYPE_DELAY:
        next_node = SequenceNode.objects.filter(campaign=campaign, id=_parse_uuid(node.next_node)).first()
        if next_node and next_node.node_type == SequenceNode.TYPE_DELAY:
            due_at = now + _graph_delay_timedelta(next_node)
    elif node.node_type == SequenceNode.TYPE_CONDITION:
        matched = _graph_condition_matches(recipient, node.condition_type)
        target_id = _parse_uuid(node.true_node if matched else node.false_node)
        next_node = SequenceNode.objects.filter(campaign=campaign, id=target_id).first() if target_id else None
    elif node.node_type == SequenceNode.TYPE_EMAIL:
        next_node = node

    if not next_node:
        recipient.status = EmailSequenceRecipient.STATUS_SENT
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "next_send_at", "updated_at"])
        queue_item.status = EmailSequenceQueue.STATUS_DONE
        queue_item.error_message = ""
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 0, ""

    hop = int((queue_item.metadata or {}).get("hop") or queue_item.step_number or 1) + 1
    next_meta, next_meta_error = _graph_next_metadata(queue_item, next_node.id)
    if next_meta is None:
        recipient.status = EmailSequenceRecipient.STATUS_SENT
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "next_send_at", "updated_at"])
        queue_item.status = EmailSequenceQueue.STATUS_DONE
        queue_item.error_message = next_meta_error[:255]
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 1, next_meta_error
    _graph_enqueue_node(campaign, recipient, next_node, due_at, hop=hop, metadata=next_meta)
    recipient.next_send_at = _apply_campaign_send_rules(campaign, due_at)
    recipient.save(update_fields=["next_send_at", "updated_at"])
    queue_item.status = EmailSequenceQueue.STATUS_DONE
    queue_item.error_message = ""
    queue_item.save(update_fields=["status", "error_message", "updated_at"])
    return 0, 0, ""


def _tick_graph_campaign(campaign, ignore_window=False):
    now = timezone.now()
    tick_started_at = now
    if not ignore_window and not _campaign_send_window_is_open(campaign, now):
        return 0, 0, ""

    today = timezone.localdate()
    remaining = None
    if int(getattr(campaign, "daily_limit", 0) or 0) > 0:
        already_sent_today = OutboundEmail.objects.filter(
            campaign=campaign,
            status=OutboundEmail.STATUS_SENT,
            sent_at__date=today,
        ).count()
        remaining = max((campaign.daily_limit or 0) - already_sent_today, 0)
        if remaining <= 0:
            return 0, 0, ""

    sent = 0
    skipped = 0
    first_error = ""
    while True:
        queue_items = (
            EmailSequenceQueue.objects.filter(
                campaign=campaign,
                status=EmailSequenceQueue.STATUS_PENDING,
                due_at__lte=now,
            )
            .select_related("recipient", "recipient__contact")
            .order_by("due_at", "id")[:600]
        )
        batch_progress = False
        for queue_item in queue_items:
            if bool((queue_item.metadata or {}).get("defer_until_next_tick")) and queue_item.created_at >= tick_started_at:
                continue
            node_id = _parse_uuid((queue_item.metadata or {}).get("node_id"))
            if not node_id:
                continue
            node = SequenceNode.objects.filter(campaign=campaign, id=node_id).first()
            if not node:
                queue_item.status = EmailSequenceQueue.STATUS_SKIPPED
                queue_item.error_message = "Node not found."
                queue_item.save(update_fields=["status", "error_message", "updated_at"])
                skipped += 1
                batch_progress = True
                continue

            if queue_item.item_type == EmailSequenceQueue.TYPE_SEND and node.node_type == SequenceNode.TYPE_EMAIL:
                if sent >= remaining:
                    continue
                batch_progress = True
                sent_inc, skipped_inc, error_msg = _process_graph_send_item(campaign, queue_item, now)
                sent += sent_inc
                skipped += skipped_inc
                if error_msg and not first_error:
                    first_error = error_msg
            else:
                batch_progress = True
                _sent_inc, skipped_inc, error_msg = _process_graph_evaluate_item(campaign, queue_item, now)
                skipped += skipped_inc
                if error_msg and not first_error:
                    first_error = error_msg
        if not batch_progress:
            break

    has_pending_queue = EmailSequenceQueue.objects.filter(
        campaign=campaign,
        status=EmailSequenceQueue.STATUS_PENDING,
    ).exists()
    has_pending_recipients = campaign.recipients.filter(status=EmailSequenceRecipient.STATUS_PENDING).exists()
    if not has_pending_queue and not has_pending_recipients and campaign.status != EmailSequenceCampaign.STATUS_COMPLETED:
        campaign.status = EmailSequenceCampaign.STATUS_COMPLETED
        campaign.save(update_fields=["status", "updated_at"])
    return sent, skipped, first_error


def _choose_step_variant(step, recipient):
    if not step.ab_enabled:
        return None
    variants = list(step.variants.filter(is_active=True).order_by("variant_key"))
    if len(variants) < 2:
        return None

    winner_key = _clean_value(step.ab_winner_variant).upper()
    if winner_key:
        for variant in variants:
            if variant.variant_key.upper() == winner_key:
                return variant

    bucket = _clean_value(getattr(recipient, "ab_bucket", "")).upper()
    if bucket:
        for variant in variants:
            if variant.variant_key.upper() == bucket:
                return variant

    total_weight = sum(max(variant.weight, 1) for variant in variants)
    threshold = random.randint(1, total_weight)
    running = 0
    chosen = variants[0]
    for variant in variants:
        running += max(variant.weight, 1)
        if threshold <= running:
            chosen = variant
            break
    recipient.ab_bucket = chosen.variant_key.upper()
    recipient.save(update_fields=["ab_bucket", "updated_at"])
    return chosen


def _maybe_finalize_ab_winner(step):
    if not step.ab_enabled or _clean_value(step.ab_winner_variant):
        return
    variants = list(step.variants.filter(is_active=True))
    if len(variants) < 2:
        return
    total_sent = sum(v.sent_count or 0 for v in variants)
    sample_target = max(int(getattr(step.campaign, "ab_test_sample_size", 40) or 40), 2)
    if total_sent < sample_target:
        return

    def _variant_score(item):
        sent = max(item.sent_count or 0, 1)
        open_rate = (item.open_count or 0) / sent
        click_rate = (item.click_count or 0) / sent
        reply_rate = (item.reply_count or 0) / sent
        return (open_rate, click_rate, reply_rate, item.sent_count or 0)

    winner = sorted(variants, key=_variant_score, reverse=True)[0]
    step.ab_winner_variant = winner.variant_key.upper()
    step.save(update_fields=["ab_winner_variant", "updated_at"])


def _process_advanced_send_item(campaign, queue_item, now):
    if not _claim_pending_queue_item(queue_item.id, now):
        return 0, 0, ""
    queue_item.status = EmailSequenceQueue.STATUS_PROCESSING
    recipient = queue_item.recipient
    if not _smtp_sequence_ready():
        queue_item.status = EmailSequenceQueue.STATUS_FAILED
        queue_item.error_message = _delivery_not_ready_message()[:255]
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 1, _delivery_not_ready_message()

    step = EmailSequenceStep.objects.filter(campaign=campaign, step_number=queue_item.step_number).first()
    if not step:
        missing_step = int(queue_item.step_number or 0)
        queue_item.status = EmailSequenceQueue.STATUS_SKIPPED
        queue_item.error_message = f"Step #{missing_step} not found (sequence was likely edited after launch)."
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 1, ""

    if recipient.status != EmailSequenceRecipient.STATUS_PENDING:
        queue_item.status = EmailSequenceQueue.STATUS_SKIPPED
        queue_item.error_message = "Recipient not pending."
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 0, ""

    # Hard guard: never send before recipient's scheduled next_send_at.
    if recipient.next_send_at and now < recipient.next_send_at:
        queue_item.due_at = recipient.next_send_at
        queue_item.save(update_fields=["due_at", "updated_at"])
        return 0, 0, ""

    if campaign.stop_on_reply and recipient.has_replied:
        recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
        recipient.suppression_reason = "replied"
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
        queue_item.status = EmailSequenceQueue.STATUS_CANCELLED
        queue_item.save(update_fields=["status", "updated_at"])
        return 0, 1, ""
    if campaign.stop_on_open and recipient.has_opened:
        recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
        recipient.suppression_reason = "opened"
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
        queue_item.status = EmailSequenceQueue.STATUS_CANCELLED
        queue_item.save(update_fields=["status", "updated_at"])
        return 0, 1, ""
    if campaign.stop_on_click and recipient.has_clicked:
        recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
        recipient.suppression_reason = "clicked"
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
        queue_item.status = EmailSequenceQueue.STATUS_CANCELLED
        queue_item.save(update_fields=["status", "updated_at"])
        return 0, 1, ""
    if _suppress_recipient_if_needed(recipient):
        queue_item.status = EmailSequenceQueue.STATUS_CANCELLED
        queue_item.save(update_fields=["status", "updated_at"])
        return 0, 1, ""

    variant = _choose_step_variant(step, recipient)
    contact = recipient.contact
    subject_template = variant.subject if variant else step.subject
    body_template = variant.body_html if variant else step.body_html
    unsubscribe_url = _build_unsubscribe_url_for_email(contact.email)
    subscribe_url = _build_subscribe_url_for_email(contact.email)
    personalized_body = _personalize_html(body_template, contact)
    base_html = _append_unsubscribe_footer(personalized_body, unsubscribe_url, subscribe_url)
    subject = _personalize_html(subject_template, contact)
    outbound = OutboundEmail.objects.create(
        to_emails=contact.email,
        subject=subject,
        body_html=base_html,
        status=OutboundEmail.STATUS_DRAFT,
        campaign=campaign,
        recipient=recipient,
        step_number=step.step_number,
    )
    body_html = _apply_tracking(base_html, outbound.id)
    body_text = _strip_html_text(base_html)
    reply_to = _resolve_campaign_reply_to(campaign)
    try:
        _send_email_message(
            subject=subject,
            body_text=body_text,
            body_html=body_html,
            from_email=_resolve_campaign_from_email(campaign),
            to=[contact.email],
            reply_to=reply_to,
            headers=_build_message_headers(unsubscribe_url=unsubscribe_url, is_sequence=True),
        )
    except Exception as error:
        outbound.status = OutboundEmail.STATUS_DRAFT
        outbound.save(update_fields=["status", "updated_at"])
        _will_retry, error_text = _handle_queue_delivery_failure(queue_item, error, now)
        return 0, 1, error_text

    outbound.body_html = body_html
    outbound.status = OutboundEmail.STATUS_SENT
    outbound.sent_at = timezone.now()
    outbound.save(update_fields=["body_html", "status", "sent_at", "updated_at"])
    recipient.current_step = max(int(recipient.current_step or 0), step.step_number)
    recipient.last_sent_at = now
    recipient.save(update_fields=["current_step", "last_sent_at", "updated_at"])
    queue_item.status = EmailSequenceQueue.STATUS_SENT
    queue_item.variant_key = (variant.variant_key if variant else queue_item.variant_key or "").upper()
    queue_item.metadata = {**(queue_item.metadata or {}), "outbound_id": outbound.id}
    queue_item.error_message = ""
    queue_item.save(update_fields=["status", "variant_key", "metadata", "error_message", "updated_at"])
    _log_sequence_event(
        campaign=campaign,
        recipient=recipient,
        outbound_email=outbound,
        event_type=EmailSequenceEvent.TYPE_SENT,
        step_number=step.step_number,
        metadata={"variant_key": queue_item.variant_key} if queue_item.variant_key else {},
    )

    if variant:
        variant.sent_count = (variant.sent_count or 0) + 1
        variant.save(update_fields=["sent_count", "updated_at"])
        _maybe_finalize_ab_winner(step)

    next_step = EmailSequenceStep.objects.filter(campaign=campaign, step_number=step.step_number + 1).first()
    if step.condition_type != EmailSequenceStep.CONDITION_ALWAYS:
        wait_delta = _to_timedelta(step.condition_wait_value, step.condition_wait_unit)
        evaluate_due = now + wait_delta
        _enqueue_queue_item(
            campaign=campaign,
            recipient=recipient,
            step_number=step.step_number,
            item_type=EmailSequenceQueue.TYPE_EVALUATE,
            due_at=evaluate_due,
            resend_attempt=queue_item.resend_attempt,
            variant_key=queue_item.variant_key,
            metadata={"source_outbound_id": outbound.id},
        )
        recipient.next_send_at = _apply_campaign_send_rules(campaign, evaluate_due)
        recipient.save(update_fields=["next_send_at", "updated_at"])
    elif next_step:
        next_due = now + timedelta(days=next_step.delay_days)
        _enqueue_queue_item(
            campaign=campaign,
            recipient=recipient,
            step_number=next_step.step_number,
            item_type=EmailSequenceQueue.TYPE_SEND,
            due_at=next_due,
        )
        recipient.next_send_at = _apply_campaign_send_rules(campaign, next_due)
        recipient.save(update_fields=["next_send_at", "updated_at"])
    else:
        recipient.status = EmailSequenceRecipient.STATUS_SENT
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "next_send_at", "updated_at"])
    return 1, 0, ""


def _process_advanced_evaluate_item(campaign, queue_item, now):
    if not _claim_pending_queue_item(queue_item.id, now):
        return 0, 0, ""
    queue_item.status = EmailSequenceQueue.STATUS_PROCESSING
    recipient = queue_item.recipient
    step = EmailSequenceStep.objects.filter(campaign=campaign, step_number=queue_item.step_number).first()
    if not step:
        missing_step = int(queue_item.step_number or 0)
        queue_item.status = EmailSequenceQueue.STATUS_SKIPPED
        queue_item.error_message = f"Step #{missing_step} not found (sequence was likely edited after launch)."
        queue_item.save(update_fields=["status", "error_message", "updated_at"])
        return 0, 1, ""

    matched = _recipient_condition_matches(recipient, step.step_number, step.condition_type)
    action = step.on_true_action if matched else step.on_false_action
    next_step = EmailSequenceStep.objects.filter(campaign=campaign, step_number=step.step_number + 1).first()

    if action == EmailSequenceStep.ACTION_RESEND:
        can_resend = queue_item.resend_attempt < max(int(step.max_resends or 0), 0)
        if can_resend:
            resend_due = now + _to_timedelta(step.resend_delay_value, step.resend_delay_unit)
            _enqueue_queue_item(
                campaign=campaign,
                recipient=recipient,
                step_number=step.step_number,
                item_type=EmailSequenceQueue.TYPE_SEND,
                due_at=resend_due,
                resend_attempt=queue_item.resend_attempt + 1,
                variant_key=queue_item.variant_key,
            )
            recipient.next_send_at = _apply_campaign_send_rules(campaign, resend_due)
            recipient.save(update_fields=["next_send_at", "updated_at"])
        elif next_step:
            next_due = now + timedelta(days=next_step.delay_days)
            _enqueue_queue_item(
                campaign=campaign,
                recipient=recipient,
                step_number=next_step.step_number,
                item_type=EmailSequenceQueue.TYPE_SEND,
                due_at=next_due,
            )
            recipient.next_send_at = _apply_campaign_send_rules(campaign, next_due)
            recipient.save(update_fields=["next_send_at", "updated_at"])
        else:
            recipient.status = EmailSequenceRecipient.STATUS_SENT
            recipient.next_send_at = None
            recipient.save(update_fields=["status", "next_send_at", "updated_at"])
    elif action == EmailSequenceStep.ACTION_STOP:
        recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
        recipient.suppression_reason = "condition_stop"
        recipient.next_send_at = None
        recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
    else:
        if next_step:
            next_due = now + timedelta(days=next_step.delay_days)
            _enqueue_queue_item(
                campaign=campaign,
                recipient=recipient,
                step_number=next_step.step_number,
                item_type=EmailSequenceQueue.TYPE_SEND,
                due_at=next_due,
            )
            recipient.next_send_at = _apply_campaign_send_rules(campaign, next_due)
            recipient.save(update_fields=["next_send_at", "updated_at"])
        else:
            recipient.status = EmailSequenceRecipient.STATUS_SENT
            recipient.next_send_at = None
            recipient.save(update_fields=["status", "next_send_at", "updated_at"])

    queue_item.status = EmailSequenceQueue.STATUS_DONE
    queue_item.error_message = ""
    queue_item.save(update_fields=["status", "error_message", "updated_at"])
    return 0, 0, ""


def _tick_advanced_campaign(campaign, ignore_window=False):
    now = timezone.now()
    if not ignore_window and not _campaign_send_window_is_open(campaign, now):
        return 0, 0, ""

    today = timezone.localdate()
    remaining = None
    if int(getattr(campaign, "daily_limit", 0) or 0) > 0:
        already_sent_today = OutboundEmail.objects.filter(
            campaign=campaign,
            status=OutboundEmail.STATUS_SENT,
            sent_at__date=today,
        ).count()
        remaining = max((campaign.daily_limit or 0) - already_sent_today, 0)
        if remaining <= 0:
            return 0, 0, ""

    sent = 0
    skipped = 0
    first_error = ""
    while True:
        queue_items = (
            EmailSequenceQueue.objects.filter(
                campaign=campaign,
                status=EmailSequenceQueue.STATUS_PENDING,
                due_at__lte=now,
            )
            .select_related("recipient", "recipient__contact")
            .order_by("due_at", "id")[:600]
        )
        batch_progress = False
        for queue_item in queue_items:
            if queue_item.item_type == EmailSequenceQueue.TYPE_SEND:
                if remaining is not None and sent >= remaining:
                    continue
                batch_progress = True
                sent_inc, skipped_inc, error_msg = _process_advanced_send_item(campaign, queue_item, now)
                sent += sent_inc
                skipped += skipped_inc
                if error_msg and not first_error:
                    first_error = error_msg
                continue

            batch_progress = True
            _sent_inc, skipped_inc, error_msg = _process_advanced_evaluate_item(campaign, queue_item, now)
            skipped += skipped_inc
            if error_msg and not first_error:
                first_error = error_msg
        if not batch_progress:
            break

    has_pending_queue = EmailSequenceQueue.objects.filter(
        campaign=campaign,
        status=EmailSequenceQueue.STATUS_PENDING,
    ).exists()
    has_pending_recipients = campaign.recipients.filter(status=EmailSequenceRecipient.STATUS_PENDING).exists()
    if not has_pending_queue and not has_pending_recipients and campaign.status != EmailSequenceCampaign.STATUS_COMPLETED:
        campaign.status = EmailSequenceCampaign.STATUS_COMPLETED
        campaign.save(update_fields=["status", "updated_at"])
    return sent, skipped, first_error


def _tick_sequence_campaign(campaign, ignore_window=False):
    if campaign.start_node and campaign.nodes.exists():
        return _tick_graph_campaign(campaign, ignore_window=ignore_window)
    if bool(getattr(campaign, "advanced_mode", False)):
        return _tick_advanced_campaign(campaign, ignore_window=ignore_window)
    return _tick_campaign(campaign, ignore_window=ignore_window)


def _maybe_tick_sequences_on_request():
    if not bool(getattr(settings, "AUTO_SEQUENCE_TICK_ON_REQUEST", True)):
        return

    interval_seconds = max(int(getattr(settings, "AUTO_SEQUENCE_TICK_INTERVAL_SECONDS", 30)), 10)
    now_ts = int(timezone.now().timestamp())
    last_key = "falayn:auto_sequence_tick:last_ts"
    lock_key = "falayn:auto_sequence_tick:lock"
    last_ts = cache.get(last_key)
    if last_ts and (now_ts - int(last_ts)) < interval_seconds:
        return
    if not cache.add(lock_key, "1", timeout=interval_seconds):
        return

    try:
        cache.set(last_key, now_ts, timeout=interval_seconds * 3)
        _activate_due_campaigns(is_automation=False)
        campaigns = EmailSequenceCampaign.objects.filter(
            is_automation=False,
            status=EmailSequenceCampaign.STATUS_RUNNING,
        ).order_by("-updated_at")[:30]
        for campaign in campaigns:
            _tick_sequence_campaign(campaign)
    except Exception:
        return


def _is_hhmm(value):
    if len(value) != 5 or value[2] != ":":
        return False
    hh = value[:2]
    mm = value[3:]
    if not (hh.isdigit() and mm.isdigit()):
        return False
    h = int(hh)
    m = int(mm)
    return 0 <= h <= 23 and 0 <= m <= 59


def _parse_hhmm(value, fallback):
    text = _clean_value(value)
    if _is_hhmm(text):
        return dt_time(hour=int(text[:2]), minute=int(text[3:5]))
    return fallback


def _campaign_send_window_is_open(campaign, now_utc):
    # Graph sequence builder does not expose send-window controls.
    # Keep graph campaigns delay/condition driven without hidden time-window blocking.
    if bool(getattr(campaign, "start_node", None)):
        return True

    timezone_name = _clean_value(getattr(campaign, "send_timezone", "")) or "Asia/Kolkata"
    try:
        tz = ZoneInfo(timezone_name)
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")

    local_now = timezone.localtime(now_utc, tz)
    start = _parse_hhmm(getattr(campaign, "send_window_start", "09:00"), dt_time(hour=9, minute=0))
    end = _parse_hhmm(getattr(campaign, "send_window_end", "18:00"), dt_time(hour=18, minute=0))
    current = local_now.time().replace(second=0, microsecond=0)

    if start <= end:
        return start <= current <= end
    return current >= start or current <= end


def _email_transport_mode():
    mode = _clean_value(getattr(settings, "EMAIL_TRANSPORT", "smtp")).lower()
    return "api" if mode == "api" else "smtp"


def _email_api_provider():
    provider = _clean_value(getattr(settings, "EMAIL_API_PROVIDER", "sendgrid")).lower()
    if provider in {"resend", "sendgrid"}:
        return provider
    return "sendgrid"


def _delivery_not_ready_message():
    if _email_transport_mode() == "api":
        provider = _email_api_provider()
        return (
            "Email API transport is not fully configured. "
            f"Set EMAIL_TRANSPORT=api, EMAIL_API_PROVIDER={provider}, and EMAIL_API_KEY."
        )
    return "SMTP is not fully configured. Set EMAIL_HOST, EMAIL_HOST_USER, and EMAIL_HOST_PASSWORD."


def _smtp_sequence_ready():
    if _email_transport_mode() == "api":
        return bool(_clean_value(getattr(settings, "EMAIL_API_KEY", "")))
    return bool(
        _clean_value(getattr(settings, "EMAIL_HOST", ""))
        and _clean_value(getattr(settings, "EMAIL_HOST_USER", ""))
        and _clean_value(getattr(settings, "EMAIL_HOST_PASSWORD", ""))
    )


def _resolve_smtp_sender_email(preferred_email=""):
    smtp_user = _clean_value(getattr(settings, "EMAIL_HOST_USER", "")).lower()
    default_from = _clean_value(getattr(settings, "DEFAULT_FROM_EMAIL", "")).lower()
    preferred = _clean_value(preferred_email).lower()

    for candidate in (smtp_user, preferred, default_from):
        if not candidate:
            continue
        try:
            validate_email(candidate)
            return candidate
        except ValidationError:
            continue
    return ""


def _resolve_campaign_from_email(campaign):
    sender_name = _clean_value(getattr(campaign, "sender_name", ""))
    sender_email = _clean_value(getattr(campaign, "sender_email", "")).lower()
    smtp_user_email = _resolve_smtp_sender_email(sender_email)

    try:
        if sender_email:
            validate_email(sender_email)
        else:
            sender_email = ""
    except ValidationError:
        sender_email = ""

    # Use SMTP account address first for reliable delivery.
    final_email = smtp_user_email or sender_email
    if sender_name and final_email:
        return formataddr((sender_name, final_email))
    return final_email


def _resolve_campaign_reply_to(campaign):
    sender_email = _clean_value(getattr(campaign, "sender_email", "")).lower()
    try:
        if sender_email:
            validate_email(sender_email)
            return sender_email
    except ValidationError:
        return ""
    return ""


def _build_message_headers(unsubscribe_url="", is_sequence=True):
    headers = {}
    if unsubscribe_url:
        headers["List-Unsubscribe"] = f"<{unsubscribe_url}>"
        headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    if is_sequence:
        headers["Auto-Submitted"] = "auto-generated"
        headers["X-Auto-Response-Suppress"] = "All"
    return headers


def _apply_message_headers(message, unsubscribe_url="", is_sequence=True):
    message.extra_headers = _build_message_headers(unsubscribe_url=unsubscribe_url, is_sequence=is_sequence)


def _post_json(url, payload, headers):
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=45) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            body = resp.read().decode("utf-8", errors="replace")
            return status, body
    except urllib.error.HTTPError as error:
        response_body = ""
        try:
            response_body = error.read().decode("utf-8", errors="replace")
        except Exception:
            response_body = _clean_value(str(error))
        raise RuntimeError(f"HTTP {getattr(error, 'code', 0)}: {response_body[:240]}") from error
    except urllib.error.URLError as error:
        raise RuntimeError(f"Network error: {_clean_value(error.reason) or _clean_value(str(error))}") from error


def _send_via_sendgrid_api(
    subject,
    body_text,
    body_html,
    from_email,
    to,
    cc=None,
    bcc=None,
    reply_to="",
    headers=None,
    attachments=None,
):
    api_key = _clean_value(getattr(settings, "EMAIL_API_KEY", ""))
    endpoint = _clean_value(getattr(settings, "SENDGRID_API_URL", "")) or "https://api.sendgrid.com/v3/mail/send"
    if not api_key:
        raise RuntimeError("Missing EMAIL_API_KEY for SendGrid.")
    personalizations = [{"to": [{"email": item} for item in to]}]
    if cc:
        personalizations[0]["cc"] = [{"email": item} for item in cc]
    if bcc:
        personalizations[0]["bcc"] = [{"email": item} for item in bcc]

    payload = {
        "personalizations": personalizations,
        "from": {"email": from_email},
        "subject": subject,
        "content": [
            {"type": "text/plain", "value": body_text or ""},
            {"type": "text/html", "value": body_html or ""},
        ],
    }
    if reply_to:
        payload["reply_to"] = {"email": reply_to}
    if headers:
        payload["headers"] = headers
    if attachments:
        payload["attachments"] = [
            {
                "content": base64.b64encode(item["content_bytes"]).decode("ascii"),
                "filename": item["name"],
                "type": item["content_type"],
                "disposition": "attachment",
            }
            for item in attachments
        ]

    status, body = _post_json(
        endpoint,
        payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )
    if status < 200 or status >= 300:
        raise RuntimeError(f"SendGrid request failed ({status}). {body[:200]}")


def _send_via_resend_api(
    subject,
    body_text,
    body_html,
    from_email,
    to,
    cc=None,
    bcc=None,
    reply_to="",
    headers=None,
    attachments=None,
):
    api_key = _clean_value(getattr(settings, "EMAIL_API_KEY", ""))
    endpoint = _clean_value(getattr(settings, "RESEND_API_URL", "")) or "https://api.resend.com/emails"
    if not api_key:
        raise RuntimeError("Missing EMAIL_API_KEY for Resend.")
    payload = {
        "from": from_email,
        "to": to,
        "subject": subject,
        "text": body_text or "",
        "html": body_html or "",
    }
    if cc:
        payload["cc"] = cc
    if bcc:
        payload["bcc"] = bcc
    if reply_to:
        payload["reply_to"] = reply_to
    if headers:
        payload["headers"] = headers
    if attachments:
        payload["attachments"] = [
            {
                "filename": item["name"],
                "content": base64.b64encode(item["content_bytes"]).decode("ascii"),
            }
            for item in attachments
        ]

    status, body = _post_json(
        endpoint,
        payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )
    if status < 200 or status >= 300:
        raise RuntimeError(f"Resend request failed ({status}). {body[:200]}")


def _send_email_message(
    subject,
    body_text,
    body_html,
    from_email,
    to,
    cc=None,
    bcc=None,
    reply_to="",
    headers=None,
    attachments=None,
):
    to_list = [item for item in (to or []) if _clean_value(item)]
    cc_list = [item for item in (cc or []) if _clean_value(item)]
    bcc_list = [item for item in (bcc or []) if _clean_value(item)]
    if not to_list:
        raise RuntimeError("No recipient provided.")

    if _email_transport_mode() == "api":
        provider = _email_api_provider()
        if provider == "resend":
            _send_via_resend_api(
                subject=subject,
                body_text=body_text,
                body_html=body_html,
                from_email=from_email,
                to=to_list,
                cc=cc_list,
                bcc=bcc_list,
                reply_to=reply_to,
                headers=headers,
                attachments=attachments,
            )
            return
        _send_via_sendgrid_api(
            subject=subject,
            body_text=body_text,
            body_html=body_html,
            from_email=from_email,
            to=to_list,
            cc=cc_list,
            bcc=bcc_list,
            reply_to=reply_to,
            headers=headers,
            attachments=attachments,
        )
        return

    message = EmailMultiAlternatives(
        subject=subject,
        body=body_text,
        from_email=from_email,
        to=to_list,
        cc=cc_list or None,
        bcc=bcc_list or None,
        reply_to=[reply_to] if reply_to else None,
    )
    message.extra_headers = headers or {}
    message.attach_alternative(body_html or "", "text/html")
    for item in (attachments or []):
        message.attach(item["name"], item["content_bytes"], item["content_type"])
    message.send(fail_silently=False)


def _suppress_recipient_if_needed(recipient):
    contact = getattr(recipient, "contact", None)
    if not contact:
        return False
    reason = ""
    if contact.is_unsubscribed:
        reason = "unsubscribed"
    elif contact.is_bounced:
        reason = "bounced"
    if not reason:
        return False
    recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
    recipient.suppression_reason = reason
    recipient.next_send_at = None
    recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
    return True


def _openai_responses_text(api_key, model, prompt):
    req = {
        "model": model,
        "input": prompt,
    }
    data = json.dumps(req).encode("utf-8")
    request = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=data,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as resp:
        raw = resp.read().decode("utf-8")
    payload = json.loads(raw)
    # Try common shapes.
    if isinstance(payload, dict) and isinstance(payload.get("output_text"), str) and payload["output_text"].strip():
        return payload["output_text"].strip()
    out = payload.get("output")
    if isinstance(out, list):
        texts = []
        for item in out:
            content = item.get("content") if isinstance(item, dict) else None
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        texts.append(part["text"])
        if texts:
            return "\n".join(texts).strip()
    raise ValueError("No text in OpenAI response")


def sequence_contacts(request):
    query = _clean_value(request.GET.get("q")).lower()
    contacts_qs = Contact.objects.all()
    if query:
        contacts_qs = contacts_qs.filter(
            Q(email__icontains=query)
            | Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(company__icontains=query)
        )

    contacts_qs = contacts_qs.order_by("first_name", "last_name", "email")[:400]
    rows = []
    for contact in contacts_qs:
        rows.append(
            {
                "id": contact.id,
                "email": contact.email,
                "first_name": contact.first_name,
                "last_name": contact.last_name,
                "full_name": _contact_display_name(contact),
                "company": contact.company,
                "contact_type": contact.contact_type,
                "is_unsubscribed": contact.is_unsubscribed,
                "is_bounced": contact.is_bounced,
            }
        )
    return JsonResponse({"ok": True, "contacts": rows, "count": len(rows)})


def _contact_display_name(contact):
    first = _clean_value(getattr(contact, "first_name", ""))
    last = _clean_value(getattr(contact, "last_name", ""))
    combined = f"{first} {last}".strip()
    if combined:
        return combined

    email = _clean_value(getattr(contact, "email", ""))
    if "@" not in email:
        return "(No name)"

    local = email.split("@", 1)[0]
    parts = [piece for piece in re.split(r"[._-]+", local) if piece]
    if not parts:
        return "(No name)"
    return " ".join(part.capitalize() for part in parts[:3])


@require_POST
@_enforce_write_auth
def launch_email_sequence(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    cleaned, error_message = _clean_sequence_payload(payload)
    if error_message:
        return JsonResponse({"ok": False, "message": error_message}, status=400)

    if not _smtp_sequence_ready():
        return JsonResponse(
            {
                "ok": False,
                "message": _delivery_not_ready_message(),
            },
            status=400,
        )

    with transaction.atomic():
        # Try to reuse a recently autosaved draft to avoid duplicate campaigns
        # created by frontend autosave. Prefer drafts updated within the last
        # 5 minutes that have no recipients.
        campaign = None
        recent_draft = (
            EmailSequenceCampaign.objects.filter(
                is_automation=False,
                status=EmailSequenceCampaign.STATUS_DRAFT,
                sender_email=cleaned["sender_email"],
                template_key=cleaned["template_key"],
            )
            .order_by("-updated_at")
            .first()
        )
        if recent_draft and (timezone.now() - recent_draft.updated_at).total_seconds() <= 300 and recent_draft.recipients.count() == 0:
            campaign = recent_draft

        if not campaign:
            campaign = EmailSequenceCampaign.objects.create(
                template_key=cleaned["template_key"],
                sender_name=cleaned["sender_name"],
                sender_email=cleaned["sender_email"],
                schedule_type=cleaned["schedule_type"],
                scheduled_at=cleaned["scheduled_at"],
                daily_limit=cleaned["daily_limit"],
                include_unsubscribe=cleaned["include_unsubscribe"],
                select_mode=cleaned["select_mode"],
                status=EmailSequenceCampaign.STATUS_SCHEDULED if cleaned["schedule_type"] == "later" else EmailSequenceCampaign.STATUS_RUNNING,
                advanced_mode=cleaned["advanced_mode"],
                weekdays_only=cleaned["weekdays_only"],
                preferred_send_hour=cleaned["preferred_send_hour"],
                preferred_send_minute=cleaned["preferred_send_minute"],
                ab_test_sample_size=cleaned["ab_test_sample_size"],
            )

        for idx, step in enumerate(cleaned["steps"], start=1):
            step_obj = EmailSequenceStep.objects.create(
                campaign=campaign,
                step_number=idx,
                delay_days=step["delay_days"],
                subject=step["subject"],
                body_html=step["body_html"],
                condition_type=step["condition_type"],
                condition_wait_value=step["condition_wait_value"],
                condition_wait_unit=step["condition_wait_unit"],
                on_true_action=step["on_true_action"],
                on_false_action=step["on_false_action"],
                max_resends=step["max_resends"],
                resend_delay_value=step["resend_delay_value"],
                resend_delay_unit=step["resend_delay_unit"],
                ab_enabled=step["ab_enabled"],
            )
            if step["ab_enabled"]:
                for variant in step["variants"]:
                    EmailSequenceStepVariant.objects.create(
                        step=step_obj,
                        variant_key=variant["variant_key"],
                        subject=variant["subject"],
                        body_html=variant["body_html"],
                        weight=variant["weight"],
                        is_active=True,
                    )

        contacts = _resolve_sequence_contacts(cleaned["select_mode"], cleaned["contact_ids"])
        if not contacts:
            return JsonResponse({"ok": False, "message": "No contacts selected."}, status=400)

        recipients = []
        initial_next_send_at = timezone.now() if cleaned["schedule_type"] == "now" else cleaned["scheduled_at"]
        for contact in contacts:
            suppressed_reason = ""
            status = EmailSequenceRecipient.STATUS_PENDING
            if contact.is_unsubscribed:
                suppressed_reason = "unsubscribed"
                status = EmailSequenceRecipient.STATUS_SUPPRESSED
            elif contact.is_bounced:
                suppressed_reason = "bounced"
                status = EmailSequenceRecipient.STATUS_SUPPRESSED
            recipients.append(
                EmailSequenceRecipient(
                    campaign=campaign,
                    contact=contact,
                    status=status,
                    suppression_reason=suppressed_reason,
                    current_step=0,
                    next_send_at=initial_next_send_at if status == EmailSequenceRecipient.STATUS_PENDING else None,
                    last_sent_at=None,
                )
            )
        EmailSequenceRecipient.objects.bulk_create(recipients)

        if campaign.advanced_mode:
            pending_recipients = campaign.recipients.filter(status=EmailSequenceRecipient.STATUS_PENDING).order_by("id")
            queue_rows = [
                EmailSequenceQueue(
                    campaign=campaign,
                    recipient=recipient,
                    step_number=1,
                    item_type=EmailSequenceQueue.TYPE_SEND,
                    due_at=initial_next_send_at or timezone.now(),
                    status=EmailSequenceQueue.STATUS_PENDING,
                    resend_attempt=0,
                )
                for recipient in pending_recipients
            ]
            if queue_rows:
                EmailSequenceQueue.objects.bulk_create(queue_rows)

        sent_now = 0
        skipped = 0
        tick_error = ""
        if cleaned["schedule_type"] == "now":
            # Launch-now should attempt immediate delivery even if current time is outside the normal campaign window.
            sent_now, skipped, tick_error = _tick_sequence_campaign(campaign, ignore_window=True)

    launch_message = "Sequence campaign created successfully."
    if cleaned["schedule_type"] == "now" and sent_now == 0 and skipped > 0:
        launch_message = tick_error or "Sequence created, but initial send failed. Check SMTP configuration."
    return JsonResponse(
        {
            "ok": True,
            "message": launch_message,
            "campaign_id": campaign.id,
            "status": campaign.status,
            "total_contacts": len(contacts),
            "sent_now": sent_now,
            "suppressed_or_skipped": skipped,
            "tick_error": tick_error,
        }
    )


def _clean_graph_sequence_payload(payload, require_complete_graph=True, require_contacts=True):
    if not isinstance(payload, dict):
        return {}, "Invalid payload."

    select_mode = _clean_value(payload.get("select_mode")).lower() or EmailSequenceCampaign.SELECT_MODE_SELECTED
    if select_mode not in {EmailSequenceCampaign.SELECT_MODE_ALL, EmailSequenceCampaign.SELECT_MODE_SELECTED}:
        return {}, "Select mode must be 'all' or 'selected'."
    contact_ids = payload.get("contact_ids", [])
    if select_mode == EmailSequenceCampaign.SELECT_MODE_SELECTED:
        if require_contacts and (not isinstance(contact_ids, list) or not contact_ids):
            return {}, "Select at least one contact."
        cleaned_contact_ids = []
        if isinstance(contact_ids, list):
            for item in contact_ids:
                text = _clean_value(item)
                if not text.isdigit():
                    continue
                cleaned_contact_ids.append(int(text))
        cleaned_contact_ids = sorted(set(cleaned_contact_ids))
        if require_contacts and not cleaned_contact_ids:
            return {}, "No valid contact ids provided."
    else:
        cleaned_contact_ids = []

    template_key = _clean_value(payload.get("template_key")) or "sequence_builder_graph"
    sender_name = _clean_value(payload.get("sender_name"))
    sender_email = _clean_value(payload.get("sender_email")).lower() or _resolve_smtp_sender_email()
    if not sender_email:
        return {}, "Sender email is required."
    try:
        validate_email(sender_email)
    except ValidationError:
        return {}, "Sender email is invalid."

    schedule_type = _clean_value(payload.get("schedule_type")).lower() or EmailSequenceCampaign.SCHEDULE_NOW
    if schedule_type not in {EmailSequenceCampaign.SCHEDULE_NOW, EmailSequenceCampaign.SCHEDULE_LATER}:
        return {}, "Schedule type must be 'now' or 'later'."
    scheduled_at = None
    if schedule_type == EmailSequenceCampaign.SCHEDULE_LATER:
        raw_scheduled_at = _clean_value(payload.get("scheduled_at"))
        if not raw_scheduled_at:
            return {}, "Scheduled date/time is required."
        try:
            scheduled_at = timezone.datetime.fromisoformat(raw_scheduled_at)
            if timezone.is_naive(scheduled_at):
                scheduled_at = timezone.make_aware(scheduled_at, timezone.get_current_timezone())
        except Exception:
            return {}, "Invalid scheduled date/time."

    try:
        daily_limit = int(payload.get("daily_limit", 120))
    except (TypeError, ValueError):
        return {}, "Daily limit must be a number."
    if daily_limit < 0:
        return {}, "Daily limit cannot be negative."

    include_unsubscribe = bool(payload.get("include_unsubscribe", True))
    if not include_unsubscribe:
        return {}, "Unsubscribe must stay enabled for outreach."

    try:
        preferred_send_hour = int(payload.get("preferred_send_hour", 10))
        preferred_send_minute = int(payload.get("preferred_send_minute", 0))
    except (TypeError, ValueError):
        return {}, "Preferred send time is invalid."
    preferred_send_hour = min(max(preferred_send_hour, 0), 23)
    preferred_send_minute = min(max(preferred_send_minute, 0), 59)
    trigger_type = _clean_value(payload.get("trigger_type")).lower() or "user_signup"
    if trigger_type not in _automation_trigger_values():
        trigger_type = "user_signup"

    nodes = payload.get("nodes")
    start_node = _parse_uuid(payload.get("start_node"))
    if not isinstance(nodes, list) or not nodes:
        return {}, "At least one graph node is required."
    if require_complete_graph and not start_node:
        return {}, "start_node is required."
    if not start_node and nodes:
        first_node_id = _parse_uuid((nodes[0] or {}).get("id")) if isinstance(nodes[0], dict) else None
        start_node = first_node_id

    valid_types = {SequenceNode.TYPE_EMAIL, SequenceNode.TYPE_DELAY, SequenceNode.TYPE_CONDITION, SequenceNode.TYPE_END}
    valid_conditions = {item[0] for item in SequenceNode.CONDITION_CHOICES}
    valid_delay_units = {"minute", "minutes", "hour", "hours", "day", "days", "month", "months"}
    cleaned_nodes = []
    known_ids = set()
    for node in nodes:
        if not isinstance(node, dict):
            return {}, "Invalid node payload."
        node_id = _parse_uuid(node.get("id"))
        node_type = _clean_value(node.get("type")).lower()
        if not node_id or node_type not in valid_types:
            return {}, "Each node must have valid id and type."
        if node_id in known_ids:
            return {}, "Duplicate node id found."
        known_ids.add(node_id)
        next_node = _parse_uuid(node.get("next"))
        true_node = _parse_uuid(node.get("true"))
        false_node = _parse_uuid(node.get("false"))
        condition_type = _clean_value(node.get("condition_type") or node.get("condition")).lower() or SequenceNode.CONDITION_ALWAYS
        if condition_type not in valid_conditions:
            condition_type = SequenceNode.CONDITION_ALWAYS
        subject = _clean_value(node.get("subject"))
        body_html = _clean_value(node.get("body_html"))
        node_name = _clean_value(node.get("name"))
        raw_delay_value = node.get("delay_value", node.get("delay_days", 0))
        try:
            delay_value = max(int(raw_delay_value), 0)
        except (TypeError, ValueError):
            delay_value = 0
        delay_unit = _clean_value(node.get("delay_unit")).lower() or "days"
        if delay_unit not in valid_delay_units:
            delay_unit = "days"
        if delay_unit in {"minute", "minutes"}:
            normalized_delay_unit = "minutes"
        elif delay_unit in {"hour", "hours"}:
            normalized_delay_unit = "hours"
        elif delay_unit in {"month", "months"}:
            normalized_delay_unit = "months"
        else:
            normalized_delay_unit = "days"
        delay_days = delay_value if normalized_delay_unit == "days" else 0
        try:
            pos_x = int(node.get("pos_x", node.get("x", 0)))
        except (TypeError, ValueError):
            pos_x = 0
        try:
            pos_y = int(node.get("pos_y", node.get("y", 0)))
        except (TypeError, ValueError):
            pos_y = 0
        pos_x = max(min(pos_x, 6000), -6000)
        pos_y = max(min(pos_y, 6000), -6000)

        if require_complete_graph and node_type == SequenceNode.TYPE_EMAIL and (not subject or not body_html):
            return {}, "Every email node must include a subject and an email body."
        if node_type == SequenceNode.TYPE_DELAY and delay_value <= 0:
            return {}, "Delay node must be greater than 0."
        if next_node and next_node == node_id:
            return {}, "A node cannot connect to itself."
        if true_node and true_node == node_id:
            return {}, "A node cannot connect to itself."
        if false_node and false_node == node_id:
            return {}, "A node cannot connect to itself."
        if node_type == SequenceNode.TYPE_CONDITION:
            if next_node:
                return {}, "Condition node cannot use NEXT edge."
            if require_complete_graph and (not true_node or not false_node):
                return {}, "Condition node requires both TRUE and FALSE branches."
        elif node_type == SequenceNode.TYPE_END:
            if next_node or true_node or false_node:
                return {}, "End node cannot have outgoing edges."
        else:
            if true_node or false_node:
                return {}, "Only condition nodes can use TRUE/FALSE edges."
        # Graph hardening: branch shape is validated above.

        cleaned_nodes.append(
            {
                "id": node_id,
                "node_type": node_type,
                "next_node": next_node,
                "true_node": true_node,
                "false_node": false_node,
                "condition_type": condition_type,
                "delay_days": delay_days,
                "delay_value": delay_value,
                "delay_unit": normalized_delay_unit,
                "name": node_name,
                "subject": subject,
                "body_html": body_html,
                "pos_x": pos_x,
                "pos_y": pos_y,
            }
        )

    known_set = {item["id"] for item in cleaned_nodes}
    if require_complete_graph and start_node not in known_set:
        return {}, "start_node must exist in nodes."
    for item in cleaned_nodes:
        for ref in (item["next_node"], item["true_node"], item["false_node"]):
            if ref and ref not in known_set:
                if require_complete_graph:
                    return {}, "Node connection points to unknown id."
                # Draft save should tolerate dangling refs while editing.
                if ref == item["next_node"]:
                    item["next_node"] = None
                if ref == item["true_node"]:
                    item["true_node"] = None
                if ref == item["false_node"]:
                    item["false_node"] = None

    adjacency = {}
    for item in cleaned_nodes:
        outgoing = []
        if item["node_type"] == SequenceNode.TYPE_CONDITION:
            if item["true_node"]:
                outgoing.append(item["true_node"])
            if item["false_node"]:
                outgoing.append(item["false_node"])
        elif item["next_node"]:
            outgoing.append(item["next_node"])
        adjacency[item["id"]] = outgoing

    visited = set()
    stack = [start_node]
    while stack:
        node_id = stack.pop()
        if not node_id or node_id in visited:
            continue
        visited.add(node_id)
        for target_id in adjacency.get(node_id, []):
            if target_id and target_id not in visited:
                stack.append(target_id)

    if require_complete_graph and start_node not in visited:
        return {}, "start_node is invalid or unreachable."
    if require_complete_graph and len(visited) != len(cleaned_nodes):
        return {}, "All nodes must be reachable from the start node."

    return {
        "select_mode": select_mode,
        "contact_ids": cleaned_contact_ids,
        "template_key": template_key,
        "sender_name": sender_name,
        "sender_email": sender_email,
        "schedule_type": schedule_type,
        "scheduled_at": scheduled_at,
        "daily_limit": daily_limit,
        "include_unsubscribe": include_unsubscribe,
        "preferred_send_hour": preferred_send_hour,
        "preferred_send_minute": preferred_send_minute,
        "trigger_type": trigger_type,
        "nodes": cleaned_nodes,
        "start_node": start_node,
    }, ""


@require_POST
@_enforce_write_auth
def launch_sequence_graph(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response
    cleaned, error_message = _clean_graph_sequence_payload(payload, require_complete_graph=True)
    if error_message:
        return JsonResponse({"ok": False, "message": error_message}, status=400)
    if not _smtp_sequence_ready():
        return JsonResponse(
            {
                "ok": False,
                "message": _delivery_not_ready_message(),
            },
            status=400,
        )

    launched_now = False
    with transaction.atomic():
        campaign_id_raw = _clean_value(payload.get("campaign_id"))
        campaign = None
        if campaign_id_raw.isdigit():
            campaign = EmailSequenceCampaign.objects.filter(id=int(campaign_id_raw), is_automation=False).first()
            if not campaign:
                return JsonResponse({"ok": False, "message": "Campaign not found."}, status=404)
            if campaign.status in {
                EmailSequenceCampaign.STATUS_RUNNING,
                EmailSequenceCampaign.STATUS_SCHEDULED,
            }:
                return JsonResponse({"ok": False, "message": "This sequence is already active."}, status=400)

        created_campaign = False
        if not campaign:
            # Try to reuse a recently autosaved draft to avoid duplicate campaigns.
            # Frontend autosave (`save_sequence_graph`) may create a draft before the
            # user explicitly launches. When launching, prefer updating that draft
            # instead of creating a second one.
            recent_draft = (
                EmailSequenceCampaign.objects.filter(
                    is_automation=False,
                    status=EmailSequenceCampaign.STATUS_DRAFT,
                    sender_email=cleaned["sender_email"],
                    template_key=cleaned["template_key"],
                    advanced_mode=True,
                )
                .order_by("-updated_at")
                .first()
            )
            if recent_draft:
                age_seconds = (timezone.now() - recent_draft.updated_at).total_seconds()
                if age_seconds <= 300:
                    campaign = recent_draft

        if not campaign:
            campaign = EmailSequenceCampaign.objects.create(
                template_key=cleaned["template_key"],
                sender_name=cleaned["sender_name"],
                sender_email=cleaned["sender_email"],
                schedule_type=cleaned["schedule_type"],
                scheduled_at=cleaned["scheduled_at"],
                daily_limit=cleaned["daily_limit"],
                include_unsubscribe=cleaned["include_unsubscribe"],
                select_mode=cleaned["select_mode"],
                status=EmailSequenceCampaign.STATUS_DRAFT,
                advanced_mode=True,
                preferred_send_hour=cleaned["preferred_send_hour"],
                preferred_send_minute=cleaned["preferred_send_minute"],
                start_node=cleaned["start_node"],
            )
            created_campaign = True

        campaign.template_key = cleaned["template_key"]
        campaign.sender_name = _normalize_sequence_sender_name(cleaned["sender_name"], campaign.id)
        campaign.sender_email = cleaned["sender_email"]
        campaign.schedule_type = cleaned["schedule_type"]
        campaign.scheduled_at = cleaned["scheduled_at"]
        campaign.daily_limit = cleaned["daily_limit"]
        campaign.include_unsubscribe = cleaned["include_unsubscribe"]
        campaign.select_mode = cleaned["select_mode"]
        # Graph launches that start now should become running immediately so
        # the selected contacts stay attached to the same campaign and begin sending.
        if cleaned["schedule_type"] == EmailSequenceCampaign.SCHEDULE_NOW:
            campaign.status = EmailSequenceCampaign.STATUS_RUNNING
            launched_now = True
        else:
            campaign.status = EmailSequenceCampaign.STATUS_SCHEDULED
        campaign.advanced_mode = True
        campaign.preferred_send_hour = cleaned["preferred_send_hour"]
        campaign.preferred_send_minute = cleaned["preferred_send_minute"]
        campaign.start_node = cleaned["start_node"]
        campaign.save(
            update_fields=[
                "template_key",
                "sender_name",
                "sender_email",
                "schedule_type",
                "scheduled_at",
                "daily_limit",
                "include_unsubscribe",
                "select_mode",
                "status",
                "advanced_mode",
                "preferred_send_hour",
                "preferred_send_minute",
                "start_node",
                "updated_at",
            ]
        )

        incoming_ids = {item["id"] for item in cleaned["nodes"]}
        SequenceNode.objects.filter(campaign=campaign).exclude(id__in=incoming_ids).delete()
        for item in cleaned["nodes"]:
            SequenceNode.objects.update_or_create(
                id=item["id"],
                defaults={
                    "campaign": campaign,
                    "node_type": item["node_type"],
                    "next_node": item["next_node"],
                    "true_node": item["true_node"],
                    "false_node": item["false_node"],
                    "name": item["name"],
                    "subject": item["subject"],
                    "body_html": item["body_html"],
                    "delay_days": item["delay_days"],
                    "delay_value": item["delay_value"],
                    "delay_unit": item["delay_unit"],
                    "condition_type": item["condition_type"],
                    "pos_x": item["pos_x"],
                    "pos_y": item["pos_y"],
                },
            )

        EmailSequenceQueue.objects.filter(campaign=campaign).delete()
        campaign.recipients.all().delete()

        contacts = _resolve_sequence_contacts(cleaned["select_mode"], cleaned["contact_ids"])
        if not contacts:
            return JsonResponse({"ok": False, "message": "No contacts selected."}, status=400)
        initial_due = timezone.now() if cleaned["schedule_type"] == "now" else cleaned["scheduled_at"]
        recipients = []
        for contact in contacts:
            suppressed_reason = ""
            status = EmailSequenceRecipient.STATUS_PENDING
            if contact.is_unsubscribed:
                suppressed_reason = "unsubscribed"
                status = EmailSequenceRecipient.STATUS_SUPPRESSED
            elif contact.is_bounced:
                suppressed_reason = "bounced"
                status = EmailSequenceRecipient.STATUS_SUPPRESSED
            recipients.append(
                EmailSequenceRecipient(
                    campaign=campaign,
                    contact=contact,
                    status=status,
                    suppression_reason=suppressed_reason,
                    current_step=0,
                    current_node=cleaned["start_node"] if status == EmailSequenceRecipient.STATUS_PENDING else None,
                    next_send_at=initial_due if status == EmailSequenceRecipient.STATUS_PENDING else None,
                )
            )
        EmailSequenceRecipient.objects.bulk_create(recipients)

        start_node = SequenceNode.objects.filter(campaign=campaign, id=cleaned["start_node"]).first()
        if start_node:
            queue_rows = []
            for recipient in campaign.recipients.filter(status=EmailSequenceRecipient.STATUS_PENDING).order_by("id"):
                queue_rows.append(
                    EmailSequenceQueue(
                        campaign=campaign,
                        recipient=recipient,
                        step_number=1,
                        item_type=EmailSequenceQueue.TYPE_SEND if start_node.node_type == SequenceNode.TYPE_EMAIL else EmailSequenceQueue.TYPE_EVALUATE,
                        due_at=initial_due or timezone.now(),
                        status=EmailSequenceQueue.STATUS_PENDING,
                        metadata={"node_id": str(start_node.id), "hop": 1, "visits": {str(start_node.id): 1}},
                    )
                )
            if queue_rows:
                EmailSequenceQueue.objects.bulk_create(queue_rows)

        sent_now = 0
        skipped = 0
        tick_error = ""

    sent_now = 0
    skipped = 0
    tick_error = ""
    if launched_now:
        sent_now, skipped, tick_error = _tick_sequence_campaign(campaign, ignore_window=True)

    response_message = "Sequence launched and sending started." if launched_now else "Sequence scheduled. Use Run in Sequences table to start sending."

    return JsonResponse(
        {
            "ok": True,
            "message": response_message,
            "campaign_id": campaign.id,
            "status": campaign.status,
            "created_campaign": created_campaign,
            "total_contacts": len(contacts),
            "sent_now": sent_now,
            "suppressed_or_skipped": skipped,
            "tick_error": tick_error,
        }
    )


@require_GET
@_enforce_page_auth
def notifications_feed(request):
    now = timezone.now()
    notifications = []

    smtp_ready = _smtp_sequence_ready()
    if not smtp_ready:
        notifications.append(
            {
                "level": "error",
                "title": "SMTP not ready",
                "message": _delivery_not_ready_message(),
                "at": now.isoformat(),
            }
        )

    failed_rows = (
        EmailSequenceQueue.objects.filter(status=EmailSequenceQueue.STATUS_FAILED)
        .select_related("campaign")
        .order_by("-updated_at")[:8]
    )
    for row in failed_rows:
        notifications.append(
            {
                "level": "error",
                "title": f"Delivery failed in sequence #{row.campaign_id}",
                "message": _clean_value(row.error_message) or "Queue item failed.",
                "at": timezone.localtime(row.updated_at).isoformat(),
            }
        )

    retry_rows = (
        EmailSequenceQueue.objects.filter(
            status=EmailSequenceQueue.STATUS_PENDING,
        )
        .exclude(error_message="")
        .select_related("campaign")
        .order_by("-updated_at")[:8]
    )
    for row in retry_rows:
        notifications.append(
            {
                "level": "warn",
                "title": f"Retrying send in sequence #{row.campaign_id}",
                "message": _clean_value(row.error_message) or "Delivery failed once and is queued for retry.",
                "at": timezone.localtime(row.updated_at).isoformat(),
            }
        )

    skipped_rows = (
        EmailSequenceQueue.objects.filter(
            status__in=[EmailSequenceQueue.STATUS_SKIPPED, EmailSequenceQueue.STATUS_CANCELLED]
        )
        .select_related("campaign")
        .order_by("-updated_at")[:8]
    )
    for row in skipped_rows:
        reason = _clean_value(row.error_message) or ("Delivery cancelled." if row.status == EmailSequenceQueue.STATUS_CANCELLED else "Delivery skipped.")
        notifications.append(
            {
                "level": "warn",
                "title": f"Send {row.status} in sequence #{row.campaign_id}",
                "message": reason,
                "at": timezone.localtime(row.updated_at).isoformat(),
            }
        )

    scheduled_count = EmailSequenceCampaign.objects.filter(
        is_automation=False,
        status=EmailSequenceCampaign.STATUS_SCHEDULED,
    ).count()
    if scheduled_count > 0:
        notifications.append(
            {
                "level": "info",
                "title": "Scheduled sequences",
                "message": f"{scheduled_count} sequence(s) are waiting for their scheduled time.",
                "at": now.isoformat(),
            }
        )

    running_due = EmailSequenceRecipient.objects.filter(
        campaign__is_automation=False,
        campaign__status=EmailSequenceCampaign.STATUS_RUNNING,
        status=EmailSequenceRecipient.STATUS_PENDING,
        next_send_at__isnull=False,
        next_send_at__lte=now,
    ).count()
    if running_due > 0:
        notifications.append(
            {
                "level": "warn",
                "title": "Pending sends are due",
                "message": f"{running_due} recipient(s) are due now and waiting for processing.",
                "at": now.isoformat(),
            }
        )

    overdue_cutoff = now - timedelta(minutes=10)
    overdue_count = EmailSequenceRecipient.objects.filter(
        campaign__is_automation=False,
        campaign__status=EmailSequenceCampaign.STATUS_RUNNING,
        status=EmailSequenceRecipient.STATUS_PENDING,
        next_send_at__isnull=False,
        next_send_at__lte=overdue_cutoff,
    ).count()
    if overdue_count > 0:
        notifications.append(
            {
                "level": "error",
                "title": "Overdue pending sends",
                "message": f"{overdue_count} recipient(s) are overdue by more than 10 minutes.",
                "at": now.isoformat(),
            }
        )

    # Only show daily-limit notification when an explicit, positive
    # DAILY_SEND_LIMIT is configured. If the setting is absent or zero,
    # treat as "no limit" and don't show a warning.
    raw_daily_limit = getattr(settings, "DAILY_SEND_LIMIT", None)
    if raw_daily_limit is not None:
        try:
            daily_limit = int(raw_daily_limit)
        except (TypeError, ValueError):
            daily_limit = 0
        if daily_limit > 0:
            sent_today = OutboundEmail.objects.filter(
                status=OutboundEmail.STATUS_SENT,
                sent_at__date=timezone.localdate(),
            ).count()
            if sent_today >= daily_limit:
                notifications.append(
                    {
                        "level": "warn",
                        "title": "Daily send limit reached",
                        "message": f"Sent today: {sent_today}/{daily_limit}. New sends may be delayed until tomorrow.",
                        "at": now.isoformat(),
                    }
                )

    notifications = notifications[:20]
    return JsonResponse(
        {
            "ok": True,
            "count": len(notifications),
            "notifications": notifications,
        }
    )


@require_POST
@_enforce_write_auth
def save_sequence_graph(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response
    cleaned, error_message = _clean_graph_sequence_payload(
        payload,
        require_complete_graph=False,
        require_contacts=False,
    )
    if error_message:
        return JsonResponse({"ok": False, "message": error_message}, status=400)

    campaign_id_raw = _clean_value(payload.get("campaign_id"))
    allow_create = _truthy_value(payload.get("allow_create"))
    campaign = None
    if campaign_id_raw.isdigit():
        campaign = EmailSequenceCampaign.objects.filter(id=int(campaign_id_raw), is_automation=False).first()
        if not campaign:
            return JsonResponse({"ok": False, "message": "Campaign not found."}, status=404)

    with transaction.atomic():
        created_draft = False
        if not campaign:
            if not allow_create:
                return JsonResponse({"ok": True, "message": "Autosave skipped."})
            campaign = EmailSequenceCampaign.objects.create(
                template_key=cleaned["template_key"],
                sender_name=cleaned["sender_name"],
                sender_email=cleaned["sender_email"],
                schedule_type=EmailSequenceCampaign.SCHEDULE_NOW,
                scheduled_at=None,
                daily_limit=cleaned["daily_limit"],
                include_unsubscribe=cleaned["include_unsubscribe"],
                select_mode=cleaned["select_mode"],
                status=EmailSequenceCampaign.STATUS_DRAFT,
                advanced_mode=True,
                preferred_send_hour=cleaned["preferred_send_hour"],
                preferred_send_minute=cleaned["preferred_send_minute"],
                start_node=cleaned["start_node"],
            )
            created_draft = True

        campaign.template_key = cleaned["template_key"]
        campaign.sender_name = _normalize_sequence_sender_name(cleaned["sender_name"], campaign.id)
        campaign.sender_email = cleaned["sender_email"]
        campaign.daily_limit = cleaned["daily_limit"]
        campaign.include_unsubscribe = cleaned["include_unsubscribe"]
        campaign.select_mode = cleaned["select_mode"]
        campaign.preferred_send_hour = cleaned["preferred_send_hour"]
        campaign.preferred_send_minute = cleaned["preferred_send_minute"]
        campaign.start_node = cleaned["start_node"]
        campaign.advanced_mode = True
        if campaign.status not in {
            EmailSequenceCampaign.STATUS_RUNNING,
            EmailSequenceCampaign.STATUS_SCHEDULED,
            EmailSequenceCampaign.STATUS_PAUSED,
            EmailSequenceCampaign.STATUS_COMPLETED,
        }:
            campaign.status = EmailSequenceCampaign.STATUS_DRAFT
            campaign.schedule_type = EmailSequenceCampaign.SCHEDULE_NOW
            campaign.scheduled_at = None
        campaign.save(
            update_fields=[
                "template_key",
                "sender_name",
                "sender_email",
                "daily_limit",
                "include_unsubscribe",
                "select_mode",
                "preferred_send_hour",
                "preferred_send_minute",
                "start_node",
                "advanced_mode",
                "status",
                "schedule_type",
                "scheduled_at",
                "updated_at",
            ]
        )

        incoming_ids = {item["id"] for item in cleaned["nodes"]}
        SequenceNode.objects.filter(campaign=campaign).exclude(id__in=incoming_ids).delete()
        for item in cleaned["nodes"]:
            SequenceNode.objects.update_or_create(
                id=item["id"],
                defaults={
                    "campaign": campaign,
                    "node_type": item["node_type"],
                    "next_node": item["next_node"],
                    "true_node": item["true_node"],
                    "false_node": item["false_node"],
                    "name": item["name"],
                    "subject": item["subject"],
                    "body_html": item["body_html"],
                    "delay_days": item["delay_days"],
                    "delay_value": item["delay_value"],
                    "delay_unit": item["delay_unit"],
                    "condition_type": item["condition_type"],
                    "pos_x": item["pos_x"],
                    "pos_y": item["pos_y"],
                },
            )

        if cleaned["select_mode"] == EmailSequenceCampaign.SELECT_MODE_SELECTED:
            contacts = _resolve_sequence_contacts(cleaned["select_mode"], cleaned["contact_ids"])
            selected_ids = {contact.id for contact in contacts}
            existing_map = {
                item.contact_id: item
                for item in campaign.recipients.select_related("contact").all()
            }
            to_create = []
            for contact in contacts:
                suppression_reason = ""
                recipient_status = EmailSequenceRecipient.STATUS_PENDING
                if contact.is_unsubscribed:
                    suppression_reason = "unsubscribed"
                    recipient_status = EmailSequenceRecipient.STATUS_SUPPRESSED
                elif contact.is_bounced:
                    suppression_reason = "bounced"
                    recipient_status = EmailSequenceRecipient.STATUS_SUPPRESSED
                existing = existing_map.get(contact.id)
                if existing:
                    existing.status = recipient_status
                    existing.suppression_reason = suppression_reason
                    existing.current_node = cleaned["start_node"] if recipient_status == EmailSequenceRecipient.STATUS_PENDING else None
                    existing.next_send_at = None
                    existing.current_step = 0
                    existing.save(
                        update_fields=[
                            "status",
                            "suppression_reason",
                            "current_node",
                            "next_send_at",
                            "current_step",
                            "updated_at",
                        ]
                    )
                else:
                    to_create.append(
                        EmailSequenceRecipient(
                            campaign=campaign,
                            contact=contact,
                            status=recipient_status,
                            suppression_reason=suppression_reason,
                            current_step=0,
                            current_node=cleaned["start_node"] if recipient_status == EmailSequenceRecipient.STATUS_PENDING else None,
                            next_send_at=None,
                        )
                    )
            if to_create:
                EmailSequenceRecipient.objects.bulk_create(to_create)
            if selected_ids:
                campaign.recipients.exclude(contact_id__in=selected_ids).delete()
            else:
                campaign.recipients.all().delete()

    return JsonResponse(
        {
            "ok": True,
            "campaign_id": campaign.id,
            "nodes_count": len(cleaned["nodes"]),
            "created_draft": created_draft,
            "status": campaign.status,
        }
    )


@_enforce_page_auth
def load_sequence_graph(request):
    campaign_id_raw = _clean_value(request.GET.get("campaign_id"))
    if not campaign_id_raw.isdigit():
        return JsonResponse({"ok": False, "message": "campaign_id is required."}, status=400)
    campaign = EmailSequenceCampaign.objects.filter(id=int(campaign_id_raw), is_automation=False).first()
    if not campaign:
        return JsonResponse({"ok": False, "message": "Campaign not found."}, status=404)
    nodes = list(
        campaign.nodes.order_by("created_at").values(
            "id",
            "node_type",
            "next_node",
            "true_node",
            "false_node",
            "name",
            "subject",
            "body_html",
            "delay_days",
            "delay_value",
            "delay_unit",
            "condition_type",
            "pos_x",
            "pos_y",
        )
    )
    payload_nodes = [
        {
            "id": str(node["id"]),
            "type": node["node_type"],
            "next": str(node["next_node"]) if node["next_node"] else None,
            "true": str(node["true_node"]) if node["true_node"] else None,
            "false": str(node["false_node"]) if node["false_node"] else None,
            "name": node["name"] or "",
            "subject": node["subject"] or "",
            "body_html": node["body_html"] or "",
            "delay_days": int(node["delay_days"] or 0),
            "delay_value": int(node["delay_value"] or 0),
            "delay_unit": _clean_value(node["delay_unit"]).lower() or "days",
            "condition_type": node["condition_type"] or SequenceNode.CONDITION_ALWAYS,
            "pos_x": int(node["pos_x"] or 0),
            "pos_y": int(node["pos_y"] or 0),
        }
        for node in nodes
    ]
    return JsonResponse(
        {
            "ok": True,
            "campaign_id": campaign.id,
            "start_node": str(campaign.start_node) if campaign.start_node else None,
            "nodes": payload_nodes,
            "selected_ids": [
                str(contact_id)
                for contact_id in campaign.recipients.order_by("id").values_list("contact_id", flat=True)
            ],
        }
    )


@require_POST
@_enforce_write_auth
def launch_automation_graph(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response
    cleaned, error_message = _clean_graph_sequence_payload(payload, require_complete_graph=True)
    if error_message:
        return JsonResponse({"ok": False, "message": error_message}, status=400)
    if not _smtp_sequence_ready():
        return JsonResponse(
            {
                "ok": False,
                "message": _delivery_not_ready_message(),
            },
            status=400,
        )

    with transaction.atomic():
        campaign_id_raw = _clean_value(payload.get("campaign_id"))
        campaign = None
        if campaign_id_raw.isdigit():
            campaign = EmailSequenceCampaign.objects.filter(id=int(campaign_id_raw), is_automation=True).first()
            if not campaign:
                return JsonResponse({"ok": False, "message": "Campaign not found."}, status=404)
            if campaign.status in {
                EmailSequenceCampaign.STATUS_RUNNING,
                EmailSequenceCampaign.STATUS_SCHEDULED,
            }:
                return JsonResponse({"ok": False, "message": "This automation is already active."}, status=400)

        created_campaign = False
        if not campaign:
            campaign = EmailSequenceCampaign.objects.create(
                template_key=cleaned["template_key"],
                sender_name=cleaned["sender_name"],
                sender_email=cleaned["sender_email"],
                schedule_type=cleaned["schedule_type"],
                scheduled_at=cleaned["scheduled_at"],
                daily_limit=cleaned["daily_limit"],
                include_unsubscribe=cleaned["include_unsubscribe"],
                select_mode=EmailSequenceCampaign.SELECT_MODE_ALL,
                status=EmailSequenceCampaign.STATUS_DRAFT,
                advanced_mode=True,
                preferred_send_hour=cleaned["preferred_send_hour"],
                preferred_send_minute=cleaned["preferred_send_minute"],
                start_node=cleaned["start_node"],
                is_automation=True,
                trigger_type=cleaned["trigger_type"],
            )
            created_campaign = True

        campaign.template_key = cleaned["template_key"]
        campaign.sender_name = _normalize_sequence_sender_name(cleaned["sender_name"], campaign.id)
        campaign.sender_email = cleaned["sender_email"]
        campaign.schedule_type = cleaned["schedule_type"]
        campaign.scheduled_at = cleaned["scheduled_at"]
        campaign.daily_limit = cleaned["daily_limit"]
        campaign.include_unsubscribe = cleaned["include_unsubscribe"]
        campaign.select_mode = EmailSequenceCampaign.SELECT_MODE_ALL
        campaign.status = (
            EmailSequenceCampaign.STATUS_SCHEDULED
            if cleaned["schedule_type"] == "later"
            else EmailSequenceCampaign.STATUS_RUNNING
        )
        campaign.advanced_mode = True
        campaign.preferred_send_hour = cleaned["preferred_send_hour"]
        campaign.preferred_send_minute = cleaned["preferred_send_minute"]
        campaign.start_node = cleaned["start_node"]
        campaign.is_automation = True
        campaign.trigger_type = cleaned["trigger_type"]
        campaign.save(
            update_fields=[
                "template_key",
                "sender_name",
                "sender_email",
                "schedule_type",
                "scheduled_at",
                "daily_limit",
                "include_unsubscribe",
                "select_mode",
                "status",
                "advanced_mode",
                "preferred_send_hour",
                "preferred_send_minute",
                "start_node",
                "is_automation",
                "trigger_type",
                "updated_at",
            ]
        )

        incoming_ids = {item["id"] for item in cleaned["nodes"]}
        SequenceNode.objects.filter(campaign=campaign).exclude(id__in=incoming_ids).delete()
        for item in cleaned["nodes"]:
            SequenceNode.objects.update_or_create(
                id=item["id"],
                defaults={
                    "campaign": campaign,
                    "node_type": item["node_type"],
                    "next_node": item["next_node"],
                    "true_node": item["true_node"],
                    "false_node": item["false_node"],
                    "name": item["name"],
                    "subject": item["subject"],
                    "body_html": item["body_html"],
                    "delay_days": item["delay_days"],
                    "delay_value": item["delay_value"],
                    "delay_unit": item["delay_unit"],
                    "condition_type": item["condition_type"],
                    "pos_x": item["pos_x"],
                    "pos_y": item["pos_y"],
                },
            )

        EmailSequenceQueue.objects.filter(campaign=campaign).delete()
        campaign.recipients.all().delete()

        contacts = _resolve_sequence_contacts(EmailSequenceCampaign.SELECT_MODE_ALL, [])
        if not contacts:
            return JsonResponse({"ok": False, "message": "No contacts available for automation."}, status=400)
        initial_due = timezone.now() if cleaned["schedule_type"] == "now" else cleaned["scheduled_at"]
        recipients = []
        for contact in contacts:
            suppressed_reason = ""
            status = EmailSequenceRecipient.STATUS_PENDING
            if contact.is_unsubscribed:
                suppressed_reason = "unsubscribed"
                status = EmailSequenceRecipient.STATUS_SUPPRESSED
            elif contact.is_bounced:
                suppressed_reason = "bounced"
                status = EmailSequenceRecipient.STATUS_SUPPRESSED
            recipients.append(
                EmailSequenceRecipient(
                    campaign=campaign,
                    contact=contact,
                    status=status,
                    suppression_reason=suppressed_reason,
                    current_step=0,
                    current_node=cleaned["start_node"] if status == EmailSequenceRecipient.STATUS_PENDING else None,
                    next_send_at=initial_due if status == EmailSequenceRecipient.STATUS_PENDING else None,
                )
            )
        EmailSequenceRecipient.objects.bulk_create(recipients)

        start_node = SequenceNode.objects.filter(campaign=campaign, id=cleaned["start_node"]).first()
        if start_node:
            queue_rows = []
            for recipient in campaign.recipients.filter(status=EmailSequenceRecipient.STATUS_PENDING).order_by("id"):
                queue_rows.append(
                    EmailSequenceQueue(
                        campaign=campaign,
                        recipient=recipient,
                        step_number=1,
                        item_type=EmailSequenceQueue.TYPE_SEND if start_node.node_type == SequenceNode.TYPE_EMAIL else EmailSequenceQueue.TYPE_EVALUATE,
                        due_at=initial_due or timezone.now(),
                        status=EmailSequenceQueue.STATUS_PENDING,
                        metadata={"node_id": str(start_node.id), "hop": 1, "visits": {str(start_node.id): 1}},
                    )
                )
            if queue_rows:
                EmailSequenceQueue.objects.bulk_create(queue_rows)

        sent_now = 0
        skipped = 0
        tick_error = ""
        if cleaned["schedule_type"] == "now":
            sent_now, skipped, tick_error = _tick_sequence_campaign(campaign, ignore_window=True)

    return JsonResponse(
        {
            "ok": True,
            "campaign_id": campaign.id,
            "status": campaign.status,
            "created_campaign": created_campaign,
            "total_contacts": len(contacts),
            "sent_now": sent_now,
            "suppressed_or_skipped": skipped,
            "tick_error": tick_error,
        }
    )


@require_POST
@_enforce_write_auth
def save_automation_graph(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response
    cleaned, error_message = _clean_graph_sequence_payload(
        payload,
        require_complete_graph=False,
        require_contacts=False,
    )
    if error_message:
        return JsonResponse({"ok": False, "message": error_message}, status=400)

    campaign_id_raw = _clean_value(payload.get("campaign_id"))
    allow_create = _truthy_value(payload.get("allow_create"))
    campaign = None
    if campaign_id_raw.isdigit():
        campaign = EmailSequenceCampaign.objects.filter(id=int(campaign_id_raw), is_automation=True).first()
        if not campaign:
            return JsonResponse({"ok": False, "message": "Campaign not found."}, status=404)

    with transaction.atomic():
        created_draft = False
        if not campaign:
            if not allow_create:
                return JsonResponse({"ok": True, "message": "Autosave skipped."})
            campaign = EmailSequenceCampaign.objects.create(
                template_key=cleaned["template_key"],
                sender_name=cleaned["sender_name"],
                sender_email=cleaned["sender_email"],
                schedule_type=EmailSequenceCampaign.SCHEDULE_NOW,
                scheduled_at=None,
                daily_limit=cleaned["daily_limit"],
                include_unsubscribe=cleaned["include_unsubscribe"],
                select_mode=EmailSequenceCampaign.SELECT_MODE_ALL,
                status=EmailSequenceCampaign.STATUS_DRAFT,
                advanced_mode=True,
                preferred_send_hour=cleaned["preferred_send_hour"],
                preferred_send_minute=cleaned["preferred_send_minute"],
                start_node=cleaned["start_node"],
                is_automation=True,
                trigger_type=cleaned["trigger_type"],
            )
            created_draft = True

        campaign.template_key = cleaned["template_key"]
        campaign.sender_name = _normalize_sequence_sender_name(cleaned["sender_name"], campaign.id)
        campaign.sender_email = cleaned["sender_email"]
        campaign.daily_limit = cleaned["daily_limit"]
        campaign.include_unsubscribe = cleaned["include_unsubscribe"]
        campaign.select_mode = EmailSequenceCampaign.SELECT_MODE_ALL
        campaign.preferred_send_hour = cleaned["preferred_send_hour"]
        campaign.preferred_send_minute = cleaned["preferred_send_minute"]
        campaign.start_node = cleaned["start_node"]
        campaign.advanced_mode = True
        campaign.is_automation = True
        campaign.trigger_type = cleaned["trigger_type"]
        if campaign.status not in {
            EmailSequenceCampaign.STATUS_RUNNING,
            EmailSequenceCampaign.STATUS_SCHEDULED,
            EmailSequenceCampaign.STATUS_PAUSED,
            EmailSequenceCampaign.STATUS_COMPLETED,
        }:
            campaign.status = EmailSequenceCampaign.STATUS_DRAFT
            campaign.schedule_type = EmailSequenceCampaign.SCHEDULE_NOW
            campaign.scheduled_at = None
        campaign.save(
            update_fields=[
                "template_key",
                "sender_name",
                "sender_email",
                "daily_limit",
                "include_unsubscribe",
                "select_mode",
                "preferred_send_hour",
                "preferred_send_minute",
                "start_node",
                "advanced_mode",
                "is_automation",
                "trigger_type",
                "status",
                "schedule_type",
                "scheduled_at",
                "updated_at",
            ]
        )

        incoming_ids = {item["id"] for item in cleaned["nodes"]}
        SequenceNode.objects.filter(campaign=campaign).exclude(id__in=incoming_ids).delete()
        for item in cleaned["nodes"]:
            SequenceNode.objects.update_or_create(
                id=item["id"],
                defaults={
                    "campaign": campaign,
                    "node_type": item["node_type"],
                    "next_node": item["next_node"],
                    "true_node": item["true_node"],
                    "false_node": item["false_node"],
                    "name": item["name"],
                    "subject": item["subject"],
                    "body_html": item["body_html"],
                    "delay_days": item["delay_days"],
                    "delay_value": item["delay_value"],
                    "delay_unit": item["delay_unit"],
                    "condition_type": item["condition_type"],
                    "pos_x": item["pos_x"],
                    "pos_y": item["pos_y"],
                },
            )

    return JsonResponse(
        {
            "ok": True,
            "campaign_id": campaign.id,
            "nodes_count": len(cleaned["nodes"]),
            "created_draft": created_draft,
            "status": campaign.status,
        }
    )


@_enforce_page_auth
def load_automation_graph(request):
    campaign_id_raw = _clean_value(request.GET.get("campaign_id"))
    if not campaign_id_raw.isdigit():
        return JsonResponse({"ok": False, "message": "campaign_id is required."}, status=400)
    campaign = EmailSequenceCampaign.objects.filter(id=int(campaign_id_raw), is_automation=True).first()
    if not campaign:
        return JsonResponse({"ok": False, "message": "Campaign not found."}, status=404)
    nodes = list(
        campaign.nodes.order_by("created_at").values(
            "id",
            "node_type",
            "next_node",
            "true_node",
            "false_node",
            "name",
            "subject",
            "body_html",
            "delay_days",
            "delay_value",
            "delay_unit",
            "condition_type",
            "pos_x",
            "pos_y",
        )
    )
    payload_nodes = [
        {
            "id": str(node["id"]),
            "type": node["node_type"],
            "next": str(node["next_node"]) if node["next_node"] else None,
            "true": str(node["true_node"]) if node["true_node"] else None,
            "false": str(node["false_node"]) if node["false_node"] else None,
            "name": node["name"] or "",
            "subject": node["subject"] or "",
            "body_html": node["body_html"] or "",
            "delay_days": int(node["delay_days"] or 0),
            "delay_value": int(node["delay_value"] or 0),
            "delay_unit": _clean_value(node["delay_unit"]).lower() or "days",
            "condition_type": node["condition_type"] or SequenceNode.CONDITION_ALWAYS,
            "pos_x": int(node["pos_x"] or 0),
            "pos_y": int(node["pos_y"] or 0),
        }
        for node in nodes
    ]
    return JsonResponse(
        {
            "ok": True,
            "campaign_id": campaign.id,
            "start_node": str(campaign.start_node) if campaign.start_node else None,
            "trigger_type": _clean_value(campaign.trigger_type) or "user_signup",
            "nodes": payload_nodes,
        }
    )


@_enforce_page_auth
def inbox_emails(request):
    default_tab = _clean_value(request.GET.get("tab")).lower() or "sent"
    if default_tab not in {"sent", "failed", "draft", "reply"}:
        default_tab = "sent"
    counts = _mail_hub_counts()
    mailbox_items = _mail_hub_items(default_tab)
    return render(
        request,
        "mail_hub.html",
        {
            "current_view": "inbox_emails",
            "mailbox_title": "Mail",
            "mailbox_note": "Track sent, failed, draft, and reply emails in one place.",
            "default_tab": default_tab,
            "mail_counts": counts,
            "mailbox_items": mailbox_items,
        },
    )


@_enforce_page_auth
def mail_hub_data(request):
    tab = _clean_value(request.GET.get("tab")).lower() or "sent"
    if tab not in {"sent", "failed", "draft", "reply"}:
        tab = "sent"
    return JsonResponse(
        {
            "ok": True,
            "tab": tab,
            "counts": _mail_hub_counts(),
            "items": _mail_hub_items(tab),
        }
    )


@_enforce_page_auth
def sent_emails(request):
    mailbox_items = _mailbox_items_from_queryset(
        OutboundEmail.objects.filter(status=OutboundEmail.STATUS_SENT, is_archived=False).order_by("-sent_at", "-updated_at")
    )
    return render(
        request,
        "mailbox_list.html",
        {
            "current_view": "sent_emails",
            "mailbox_title": "Sent Emails",
            "mailbox_note": "Messages you have sent from Falayn.",
            "mailbox_items": mailbox_items,
        },
    )


@_enforce_page_auth
def draft_emails(request):
    mailbox_items = _mailbox_items_from_queryset(
        OutboundEmail.objects.filter(status=OutboundEmail.STATUS_DRAFT, is_archived=False).order_by("-updated_at")
    )
    return render(
        request,
        "mailbox_list.html",
        {
            "current_view": "draft_emails",
            "mailbox_title": "Draft Emails",
            "mailbox_note": "Unfinished emails saved for later.",
            "mailbox_items": mailbox_items,
        },
    )


@_enforce_page_auth
def archived_emails(request):
    mailbox_items = _mailbox_items_from_queryset(
        OutboundEmail.objects.filter(is_archived=True).order_by("-updated_at")
    )
    return render(
        request,
        "mailbox_list.html",
        {
            "current_view": "archived_emails",
            "mailbox_title": "Archived Emails",
            "mailbox_note": "Conversation history kept out of your main view.",
            "mailbox_items": mailbox_items,
        },
    )


@_enforce_page_auth
def starred_emails(request):
    mailbox_items = _mailbox_items_from_queryset(
        OutboundEmail.objects.filter(is_starred=True, is_archived=False).order_by("-updated_at")
    )
    return render(
        request,
        "mailbox_list.html",
        {
            "current_view": "starred_emails",
            "mailbox_title": "Starred Emails",
            "mailbox_note": "Priority messages marked for quick access.",
            "mailbox_items": mailbox_items,
        },
    )


@ensure_csrf_cookie
@_enforce_page_auth
def contacts(request):
    from django.core.paginator import Paginator
    contact_rows = Contact.objects.all()
    per_page = int(request.GET.get('per_page', 13))
    page_number = request.GET.get('page')
    paginator = Paginator(contact_rows, per_page)
    page_obj = paginator.get_page(page_number)
    return render(
        request,
        'contact.html',
        {
            'current_view': 'contacts',
            'contacts': page_obj.object_list,
            'page_obj': page_obj,
            'paginator': paginator,
            'per_page': per_page,
        },
    )


@ensure_csrf_cookie
@_enforce_page_auth
def import_contacts_page(request):
    return render(request, "import_contacts.html", {"current_view": "contacts"})


@ensure_csrf_cookie
@_enforce_page_auth
def sample_contacts_download(request):
    sample_path = os.path.join(settings.BASE_DIR, "sample_contacts.csv")
    if not os.path.exists(sample_path):
        return HttpResponse("Sample file not found.", status=404)
    return FileResponse(
        open(sample_path, "rb"),
        as_attachment=True,
        filename="sample_contacts.csv",
        content_type="text/csv",
    )


@require_POST
@_enforce_write_auth
def save_email_message(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    cleaned, error_message = _clean_email_payload(payload, require_to=False)
    if error_message:
        return JsonResponse({"ok": False, "message": error_message}, status=400)

    email_row = OutboundEmail.objects.create(
        to_emails=_serialize_recipients(cleaned["to_emails"]),
        cc_emails=_serialize_recipients(cleaned["cc_emails"]),
        bcc_emails=_serialize_recipients(cleaned["bcc_emails"]),
        subject=cleaned["subject"],
        body_html=cleaned["body_html"],
        status=OutboundEmail.STATUS_SAVED,
    )
    return JsonResponse(
        {
            "ok": True,
            "message": "Email saved.",
            "email_id": email_row.id,
            "status": email_row.status,
        }
    )


@require_POST
@_enforce_write_auth
def save_email_draft(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    cleaned, error_message = _clean_email_payload(payload, require_to=False)
    if error_message:
        return JsonResponse({"ok": False, "message": error_message}, status=400)

    email_row = OutboundEmail.objects.create(
        to_emails=_serialize_recipients(cleaned["to_emails"]),
        cc_emails=_serialize_recipients(cleaned["cc_emails"]),
        bcc_emails=_serialize_recipients(cleaned["bcc_emails"]),
        subject=cleaned["subject"],
        body_html=cleaned["body_html"],
        status=OutboundEmail.STATUS_DRAFT,
    )
    return JsonResponse(
        {
            "ok": True,
            "message": "Draft saved.",
            "email_id": email_row.id,
            "status": email_row.status,
        }
    )


@require_POST
@_enforce_write_auth
def send_email_smtp(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    cleaned, error_message = _clean_email_payload(payload, require_to=True)
    if error_message:
        return JsonResponse({"ok": False, "message": error_message}, status=400)

    if not _smtp_sequence_ready():
        return JsonResponse(
            {
                "ok": False,
                "message": _delivery_not_ready_message(),
            },
            status=400,
        )

    daily_limit = int(getattr(settings, "DAILY_SEND_LIMIT", 120))
    sent_today = OutboundEmail.objects.filter(
        status=OutboundEmail.STATUS_SENT,
        sent_at__date=timezone.localdate(),
    ).count()
    if sent_today >= daily_limit:
        return JsonResponse(
            {
                "ok": False,
                "message": f"Daily send limit reached ({daily_limit}). Try again tomorrow.",
            },
            status=429,
        )
    allowed_slots = max(daily_limit - sent_today, 0)

    filtered_to, suppressed = _filter_suppressed_recipients(cleaned["to_emails"])
    filtered_to = filtered_to[:allowed_slots]
    if not filtered_to:
        reason_text = ", ".join(sorted(suppressed)) if suppressed else "suppression list"
        return JsonResponse(
            {
                "ok": False,
                "message": f"All recipients are suppressed ({reason_text}).",
            },
            status=400,
        )

    from_email = _resolve_smtp_sender_email()
    subject = cleaned["subject"] or "(No subject)"
    base_body = cleaned["body_html"] or "<p>(No body content)</p>"
    sent_count = 0
    first_send_error = None

    for recipient_email in filtered_to:
        unsubscribe_url = _build_unsubscribe_url_for_email(recipient_email, request=request)
        subscribe_url = _build_subscribe_url_for_email(recipient_email, request=request)
        body_with_unsub = _append_unsubscribe_footer(base_body, unsubscribe_url, subscribe_url)
        email_row = OutboundEmail.objects.create(
            to_emails=recipient_email,
            cc_emails=_serialize_recipients(cleaned["cc_emails"]),
            bcc_emails=_serialize_recipients(cleaned["bcc_emails"]),
            subject=subject,
            body_html=body_with_unsub,
            status=OutboundEmail.STATUS_DRAFT,
        )
        tracked_html = _apply_tracking(body_with_unsub, email_row.id, request=request)
        body_text = _strip_html_text(body_with_unsub)

        try:
            _send_email_message(
                subject=subject,
                body_text=body_text,
                body_html=tracked_html,
                from_email=from_email,
                to=[recipient_email],
                cc=cleaned["cc_emails"],
                bcc=cleaned["bcc_emails"],
                headers=_build_message_headers(unsubscribe_url=unsubscribe_url, is_sequence=False),
                attachments=cleaned["attachments"],
            )
        except Exception as error:
            if first_send_error is None:
                first_send_error = error
            email_row.status = OutboundEmail.STATUS_DRAFT
            email_row.save(update_fields=["status", "updated_at"])
            continue

        email_row.body_html = tracked_html
        email_row.status = OutboundEmail.STATUS_SENT
        email_row.sent_at = timezone.now()
        email_row.save(update_fields=["body_html", "status", "sent_at", "updated_at"])
        sent_count += 1

    if sent_count == 0:
        message = _smtp_error_message(first_send_error) if first_send_error else (
            "Email sending failed. Check SMTP host, credentials, and app password."
        )
        return JsonResponse(
            {
                "ok": False,
                "message": message,
            },
            status=500,
        )

    return JsonResponse(
        {
            "ok": True,
            "message": "Email sent successfully.",
            "sent_count": sent_count,
            "suppressed": suppressed,
            "sent_today": sent_today + sent_count,
            "daily_limit": daily_limit,
        }
    )


@require_POST
@_enforce_write_auth
def send_test_email_smtp(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    # Backward compatibility for older clients that still post `test_email`.
    if not payload.get("to") and payload.get("test_email"):
        payload["to"] = payload.get("test_email")

    cleaned, error_message = _clean_email_payload(payload, require_to=True)
    if error_message:
        return JsonResponse({"ok": False, "message": error_message}, status=400)

    if not _smtp_sequence_ready():
        return JsonResponse(
            {
                "ok": False,
                "message": _delivery_not_ready_message(),
            },
            status=400,
        )

    subject = cleaned["subject"] or "(No subject)"
    body_html = cleaned["body_html"] or "<p>(No body content)</p>"
    body_text = _strip_html_text(body_html)
    from_email = _resolve_smtp_sender_email()

    try:
        _send_email_message(
            subject=f"[Test] {subject}",
            body_text=body_text,
            body_html=body_html,
            from_email=from_email,
            to=cleaned["to_emails"],
            cc=cleaned["cc_emails"],
            bcc=cleaned["bcc_emails"],
            headers={},
            attachments=cleaned["attachments"],
        )
    except Exception as error:
        allow_simulated = bool(getattr(settings, "DEBUG", False)) and bool(
            getattr(settings, "EMAIL_TEST_ALLOW_SIMULATION", True)
        )
        if allow_simulated:
            OutboundEmail.objects.create(
                to_emails=_serialize_recipients(cleaned["to_emails"]),
                cc_emails=_serialize_recipients(cleaned["cc_emails"]),
                bcc_emails=_serialize_recipients(cleaned["bcc_emails"]),
                subject=f"[Test] {subject}",
                body_html=body_html,
                status=OutboundEmail.STATUS_DRAFT,
            )
            return JsonResponse(
                {
                    "ok": True,
                    "message": (
                        "Test email simulated locally because delivery transport is unavailable. "
                        "Configure SMTP/API to send real test emails."
                    ),
                    "simulated": True,
                }
            )
        return JsonResponse(
            {
                "ok": False,
                "message": _smtp_error_message(error),
            },
            status=500,
        )

    return JsonResponse(
        {
            "ok": True,
            "message": f"Test email sent to {', '.join(cleaned['to_emails'])}.",
        }
    )


@require_POST
@_enforce_write_auth
def email_editor_smart_compose(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    text_before_caret = _clean_value(payload.get("text_before_caret"))
    line_prefix = _clean_value(payload.get("line_prefix"))
    subject = _clean_value(payload.get("subject"))
    to_field = _clean_value(payload.get("to"))
    body_html = _clean_value(payload.get("body_html"))

    if len(text_before_caret.strip()) < 6:
        return JsonResponse({"ok": True, "completion": "", "disabled": "too_short"})

    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return JsonResponse({"ok": True, "completion": "", "disabled": "missing_api_key"})
    if "xxxx" in api_key.lower():
        return JsonResponse({"ok": True, "completion": "", "disabled": "invalid_api_key"})

    model = os.getenv("OPENAI_SMART_COMPOSE_MODEL", "").strip() or os.getenv("OPENAI_MODEL", "gpt-4.1-mini").strip() or "gpt-4.1-mini"
    compact_context = re.sub(r"\s+", " ", _strip_html_text(body_html))[-900:]
    compact_before = re.sub(r"\s+", " ", text_before_caret)[-420:]
    compact_line = line_prefix[-180:]

    prompt = (
        "You are Gmail-style Smart Compose for an email editor.\n"
        "Task: predict the immediate continuation at the cursor.\n"
        "Rules:\n"
        "- Return plain text only.\n"
        "- Do not repeat the existing prefix.\n"
        "- No quotes.\n"
        "- No explanations.\n"
        "- Continue the same sentence naturally.\n"
        "- Keep it short (typically 1-10 words).\n"
        "- If confidence is low, return an empty string.\n\n"
        "Examples:\n"
        "Prefix: I hope you are doing well\n"
        "Completion: and having a great week.\n"
        "Prefix: Please let me know\n"
        "Completion: what time works best for you.\n"
        "Prefix: Looking forward\n"
        "Completion: to hearing from you.\n\n"
        f"To: {to_field or '(none)'}\n"
        f"Subject: {subject or '(none)'}\n"
        f"Email context: {compact_context or '(empty)'}\n"
        f"Text before cursor: {compact_before}\n"
        f"Current line prefix: {compact_line}\n"
    )

    try:
        raw = _openai_responses_text(api_key, model, prompt)
    except urllib.error.HTTPError as http_error:
        if int(getattr(http_error, "code", 0) or 0) in {401, 403}:
            return JsonResponse({"ok": True, "completion": "", "disabled": "invalid_api_key"})
        if int(getattr(http_error, "code", 0) or 0) == 429:
            return JsonResponse({"ok": True, "completion": "", "disabled": "rate_limited"})
        return JsonResponse({"ok": True, "completion": ""})
    except Exception:
        return JsonResponse({"ok": True, "completion": ""})

    completion = _clean_value(raw).replace("\r", " ").replace("\n", " ")
    completion = completion.strip("`\"' ")

    if compact_line and completion.lower().startswith(compact_line.lower()):
        completion = completion[len(compact_line):].lstrip()

    if len(completion) > 180:
        completion = completion[:180].rsplit(" ", 1)[0].rstrip()

    if not re.search(r"[A-Za-z0-9]", completion):
        completion = ""

    return JsonResponse({"ok": True, "completion": completion})


@require_POST
@_enforce_write_auth
def generate_email_template(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    prompt_topic = _clean_value(payload.get("prompt"))
    if not prompt_topic:
        return JsonResponse({"ok": False, "message": "Add a prompt first."}, status=400)

    fallback_html = (
        "<h1>Welcome to Falayn</h1>"
        "<p>Hi {{name}},</p>"
        "<p>We are excited to help you grow faster with smarter hiring workflows.</p>"
        "<a href=\"https://example.com\">Get Started</a>"
    )

    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key or "xxxx" in api_key.lower():
        return JsonResponse({"ok": True, "html": fallback_html, "generated": False})

    model = os.getenv("OPENAI_TEMPLATE_MODEL", "").strip() or os.getenv("OPENAI_MODEL", "gpt-4.1-mini").strip() or "gpt-4.1-mini"
    ai_prompt = (
        "Generate a marketing email in HTML.\n"
        "STRICT RULES:\n"
        "- Use ONLY tags: h1, h2, p, a, img\n"
        "- No div, no style attributes, no script\n"
        "- CTA must be an <a href=\"...\"> link\n"
        "- Keep the structure clean and concise\n"
        "- Return HTML only\n\n"
        f"Topic: {prompt_topic}\n"
    )

    try:
        raw = _openai_responses_text(api_key, model, ai_prompt)
    except urllib.error.HTTPError as http_error:
        if int(getattr(http_error, "code", 0) or 0) in {401, 403, 429}:
            return JsonResponse({"ok": True, "html": fallback_html, "generated": False})
        return JsonResponse({"ok": False, "message": "AI template generation failed."}, status=500)
    except Exception:
        return JsonResponse({"ok": True, "html": fallback_html, "generated": False})

    generated_html = _clean_value(raw).strip()
    if not generated_html:
        generated_html = fallback_html

    return JsonResponse({"ok": True, "html": generated_html, "generated": True})


@require_POST
@_enforce_write_auth
def refine_email_template_fragment(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    instruction = _clean_value(payload.get("instruction"))
    content_html = _clean_value(payload.get("content_html"))
    full_html = _clean_value(payload.get("full_html"))
    brand = payload.get("brand") if isinstance(payload.get("brand"), dict) else {}
    tone = _clean_value(brand.get("tone")) or "professional"
    brand_name = _clean_value(brand.get("name")) or "the brand"

    if not instruction:
        return JsonResponse({"ok": False, "message": "Add a refine instruction first."}, status=400)
    if not content_html and not full_html:
        return JsonResponse({"ok": False, "message": "No content found to refine."}, status=400)

    target_html = content_html or full_html

    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key or "xxxx" in api_key.lower():
        return JsonResponse({"ok": True, "html": target_html, "refined": False})

    model = os.getenv("OPENAI_TEMPLATE_MODEL", "").strip() or os.getenv("OPENAI_MODEL", "gpt-4.1-mini").strip() or "gpt-4.1-mini"
    prompt = (
        "You are refining part of an email template.\n"
        "Return HTML only.\n"
        "Keep the same intent and structure while applying the instruction.\n"
        "Allowed tags: h1, h2, h3, p, a, img, ul, ol, li, strong, em, br, hr.\n"
        "Do not add markdown fences.\n"
        f"Brand name: {brand_name}\n"
        f"Tone: {tone}\n"
        f"Instruction: {instruction}\n\n"
        f"HTML to refine:\n{target_html}\n"
    )

    try:
        raw = _openai_responses_text(api_key, model, prompt)
    except urllib.error.HTTPError as http_error:
        if int(getattr(http_error, "code", 0) or 0) in {401, 403, 429}:
            return JsonResponse({"ok": True, "html": target_html, "refined": False})
        return JsonResponse({"ok": False, "message": "AI refine failed."}, status=500)
    except Exception:
        return JsonResponse({"ok": True, "html": target_html, "refined": False})

    refined_html = _clean_value(raw).strip()
    if not refined_html:
        refined_html = target_html

    return JsonResponse({"ok": True, "html": refined_html, "refined": True})


def track_email_open(request):
    token = _clean_value(request.GET.get("t"))
    if not token:
        return _tracking_pixel_response()

    try:
        payload = signing.loads(
            token,
            salt="falayn-open",
            max_age=int(getattr(settings, "TRACKING_LINK_TTL_SECONDS", 60 * 60 * 24 * 30)),
        )
        outbound_id = int(payload.get("m"))
    except Exception:
        return _tracking_pixel_response()

    row = OutboundEmail.objects.filter(id=outbound_id).select_related("recipient", "campaign").first()
    if not row:
        return _tracking_pixel_response()

    now = timezone.now()
    row.open_count = (row.open_count or 0) + 1
    row.last_opened_at = now
    update_fields = ["open_count", "last_opened_at", "updated_at"]
    if not row.opened_once:
        row.opened_once = True
        update_fields.append("opened_once")
    row.save(update_fields=update_fields)

    recipient = row.recipient
    campaign = row.campaign
    if recipient:
        recipient_updates = []
        if not recipient.has_opened:
            recipient.has_opened = True
            recipient.opened_at = now
            recipient_updates.extend(["has_opened", "opened_at"])
            if campaign and campaign.stop_on_open and recipient.status == EmailSequenceRecipient.STATUS_PENDING:
                recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
                recipient.suppression_reason = "opened"
                recipient.next_send_at = None
                recipient_updates.extend(["status", "suppression_reason", "next_send_at"])
        if recipient_updates:
            recipient_updates.append("updated_at")
            recipient.save(update_fields=recipient_updates)

    variant_key = _outbound_variant_key(row)
    _log_sequence_event(
        campaign=row.campaign,
        recipient=row.recipient,
        outbound_email=row,
        event_type=EmailSequenceEvent.TYPE_OPENED,
        step_number=row.step_number,
        metadata={"variant_key": variant_key} if variant_key else {},
    )
    _increment_variant_metric(row.campaign, row.step_number, variant_key, "open_count")

    return _tracking_pixel_response()


def track_email_click(request):
    token = _clean_value(request.GET.get("t"))
    if not token:
        return HttpResponse("Missing tracking token.", status=400)

    try:
        payload = signing.loads(
            token,
            salt="falayn-click",
            max_age=int(getattr(settings, "TRACKING_LINK_TTL_SECONDS", 60 * 60 * 24 * 30)),
        )
        outbound_id = int(payload.get("m"))
        target_url = _clean_value(payload.get("u"))
    except Exception:
        return HttpResponse("Invalid tracking token.", status=400)

    if not target_url:
        return HttpResponse("Invalid click URL.", status=400)
    if not re.match(r"^https?://", target_url, flags=re.IGNORECASE):
        return HttpResponse("Unsupported redirect URL.", status=400)

    row = OutboundEmail.objects.filter(id=outbound_id).select_related("recipient", "campaign").first()
    if row:
        now = timezone.now()
        row.click_count = (row.click_count or 0) + 1
        row.last_clicked_at = now
        update_fields = ["click_count", "last_clicked_at", "updated_at"]
        if not row.clicked_once:
            row.clicked_once = True
            update_fields.append("clicked_once")
        row.save(update_fields=update_fields)

        recipient = row.recipient
        campaign = row.campaign
        if recipient:
            recipient_updates = []
            if not recipient.has_clicked:
                recipient.has_clicked = True
                recipient.clicked_at = now
                recipient_updates.extend(["has_clicked", "clicked_at"])
                if campaign and campaign.stop_on_click and recipient.status == EmailSequenceRecipient.STATUS_PENDING:
                    recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
                    recipient.suppression_reason = "clicked"
                    recipient.next_send_at = None
                    recipient_updates.extend(["status", "suppression_reason", "next_send_at"])
            if recipient_updates:
                recipient_updates.append("updated_at")
                recipient.save(update_fields=recipient_updates)

        variant_key = _outbound_variant_key(row)
        _log_sequence_event(
            campaign=row.campaign,
            recipient=row.recipient,
            outbound_email=row,
            event_type=EmailSequenceEvent.TYPE_CLICKED,
            step_number=row.step_number,
            metadata={"target_url": target_url, "variant_key": variant_key} if variant_key else {"target_url": target_url},
        )
        _increment_variant_metric(row.campaign, row.step_number, variant_key, "click_count")

    return HttpResponseRedirect(target_url)


@require_POST
@_enforce_write_auth
def mailbox_message_action(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    email_id = payload.get("email_id")
    action = _clean_value(payload.get("action")).lower()
    if action not in {"toggle_star", "set_archived", "delete"}:
        return JsonResponse({"ok": False, "message": "Invalid mailbox action."}, status=400)
    try:
        email_id = int(email_id)
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "message": "Invalid email id."}, status=400)

    row = OutboundEmail.objects.filter(id=email_id).first()
    if not row:
        return JsonResponse({"ok": False, "message": "Email not found."}, status=404)

    if action == "toggle_star":
        row.is_starred = not row.is_starred
        row.save(update_fields=["is_starred", "updated_at"])
        return JsonResponse({"ok": True, "is_starred": row.is_starred})

    if action == "delete":
        row.delete()
        return JsonResponse({"ok": True, "deleted": True})

    archived = bool(payload.get("archived", True))
    row.is_archived = archived
    row.save(update_fields=["is_archived", "updated_at"])
    return JsonResponse({"ok": True, "is_archived": row.is_archived})


def unsubscribe_contact(request):
    email = _clean_value(request.GET.get("email")).lower()
    token = _clean_value(request.GET.get("token"))
    if not email or not token:
        return HttpResponse("Invalid unsubscribe link.", status=400)

    try:
        unsigned_email = signer.unsign(token, max_age=60 * 60 * 24 * 30)
    except (BadSignature, SignatureExpired):
        return HttpResponse("This unsubscribe link is invalid or expired.", status=400)

    if unsigned_email.lower() != email:
        return HttpResponse("This unsubscribe link is invalid.", status=400)

    Contact.objects.filter(email=email).update(
        is_unsubscribed=True,
        unsubscribed_at=timezone.now(),
    )
    return HttpResponse(
        "You are unsubscribed successfully. You will not receive further campaign emails.",
        status=200,
    )


def subscribe_contact(request):
    email = _clean_value(request.GET.get("email")).lower()
    token = _clean_value(request.GET.get("token"))
    if not email or not token:
        return HttpResponse("Invalid subscribe link.", status=400)

    try:
        unsigned_email = signer.unsign(token, max_age=60 * 60 * 24 * 30)
    except (BadSignature, SignatureExpired):
        return HttpResponse("This subscribe link is invalid or expired.", status=400)

    if unsigned_email.lower() != email:
        return HttpResponse("This subscribe link is invalid.", status=400)

    Contact.objects.filter(email=email).update(
        is_unsubscribed=False,
        unsubscribed_at=None,
    )
    return HttpResponse(
        "You are subscribed successfully. You will receive campaign emails again.",
        status=200,
    )


@csrf_exempt
@require_POST
def ingest_bounce_event(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    webhook_key = _clean_value(request.headers.get("X-Webhook-Key"))
    expected_key = _clean_value(getattr(settings, "BOUNCE_WEBHOOK_KEY", ""))
    if expected_key and webhook_key != expected_key:
        return JsonResponse({"ok": False, "message": "Unauthorized webhook key."}, status=401)

    email = _clean_value(payload.get("email")).lower()
    if not email:
        return JsonResponse({"ok": False, "message": "Email is required."}, status=400)

    reason = _clean_value(payload.get("reason")) or "bounce"
    updated = Contact.objects.filter(email=email).update(
        is_bounced=True,
        bounced_at=timezone.now(),
        bounce_reason=reason[:255],
    )
    now = timezone.now()
    bounced_recipients = EmailSequenceRecipient.objects.select_related("campaign").filter(contact__email=email)
    for recipient in bounced_recipients:
        _log_sequence_event(
            campaign=recipient.campaign,
            recipient=recipient,
            outbound_email=None,
            event_type=EmailSequenceEvent.TYPE_BOUNCED,
            step_number=recipient.current_step or None,
            metadata={"reason": reason[:255], "at": now.isoformat()},
        )
    return JsonResponse(
        {
            "ok": True,
            "message": "Bounce event recorded.",
            "updated_contacts": updated,
        }
    )


@csrf_exempt
@require_POST
def ingest_reply_event(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    webhook_key = _clean_value(request.headers.get("X-Webhook-Key"))
    expected_key = _clean_value(getattr(settings, "REPLY_WEBHOOK_KEY", ""))
    if expected_key and webhook_key != expected_key:
        return JsonResponse({"ok": False, "message": "Unauthorized webhook key."}, status=401)

    email = _clean_value(payload.get("email")).lower()
    campaign_id = payload.get("campaign_id")
    incoming_name = _clean_value(payload.get("name") or payload.get("from_name"))
    incoming_subject = _clean_value(payload.get("subject") or payload.get("reply_subject"))
    incoming_snippet = _clean_value(payload.get("snippet") or payload.get("message") or payload.get("reply_snippet"))
    if not email:
        return JsonResponse({"ok": False, "message": "Email is required."}, status=400)

    recipients = EmailSequenceRecipient.objects.select_related("contact", "campaign").filter(contact__email=email)
    if campaign_id and str(campaign_id).isdigit():
        recipients = recipients.filter(campaign_id=int(campaign_id))

    now = timezone.now()
    updated = 0
    for recipient in recipients:
        recipient.has_replied = True
        recipient.replied_at = now
        if recipient.campaign.stop_on_reply and recipient.status == EmailSequenceRecipient.STATUS_PENDING:
            recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
            recipient.suppression_reason = "replied"
            recipient.next_send_at = None
            recipient.save(
                update_fields=[
                    "has_replied",
                    "replied_at",
                    "status",
                    "suppression_reason",
                    "next_send_at",
                    "updated_at",
                ]
            )
        else:
            recipient.save(update_fields=["has_replied", "replied_at", "updated_at"])
        latest_outbound = (
            OutboundEmail.objects.filter(recipient=recipient, status=OutboundEmail.STATUS_SENT)
            .order_by("-sent_at", "-id")
            .first()
        )
        variant_key = _outbound_variant_key(latest_outbound)
        _log_sequence_event(
            campaign=recipient.campaign,
            recipient=recipient,
            outbound_email=latest_outbound,
            event_type=EmailSequenceEvent.TYPE_REPLIED,
            step_number=latest_outbound.step_number if latest_outbound else (recipient.current_step or None),
            metadata={
                **({"variant_key": variant_key} if variant_key else {}),
                **({"from_name": incoming_name} if incoming_name else {}),
                **({"reply_subject": incoming_subject[:255]} if incoming_subject else {}),
                **({"reply_snippet": incoming_snippet[:320]} if incoming_snippet else {}),
            },
        )
        _increment_variant_metric(
            recipient.campaign,
            latest_outbound.step_number if latest_outbound else (recipient.current_step or None),
            variant_key,
            "reply_count",
        )
        updated += 1

    return JsonResponse({"ok": True, "updated_recipients": updated})


@csrf_exempt
@require_POST
def ingest_apply_event(request):
    payload, error_response = _read_json_payload(request)
    if error_response:
        return error_response

    webhook_key = _clean_value(request.headers.get("X-Webhook-Key"))
    expected_key = _clean_value(getattr(settings, "REPLY_WEBHOOK_KEY", ""))
    if expected_key and webhook_key != expected_key:
        return JsonResponse({"ok": False, "message": "Unauthorized webhook key."}, status=401)

    email = _clean_value(payload.get("email")).lower()
    campaign_id = payload.get("campaign_id")
    if not email:
        return JsonResponse({"ok": False, "message": "Email is required."}, status=400)

    recipients = EmailSequenceRecipient.objects.select_related("campaign").filter(contact__email=email)
    if campaign_id and str(campaign_id).isdigit():
        recipients = recipients.filter(campaign_id=int(campaign_id))

    now = timezone.now()
    updated = 0
    for recipient in recipients:
        recipient.has_applied = True
        recipient.applied_at = now
        recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
        recipient.suppression_reason = "applied"
        recipient.next_send_at = None
        recipient.save(
            update_fields=[
                "has_applied",
                "applied_at",
                "status",
                "suppression_reason",
                "next_send_at",
                "updated_at",
            ]
        )
        _log_sequence_event(
            campaign=recipient.campaign,
            recipient=recipient,
            outbound_email=None,
            event_type=EmailSequenceEvent.TYPE_APPLIED,
            step_number=recipient.current_step or None,
            metadata={},
        )
        updated += 1
    return JsonResponse({"ok": True, "updated_recipients": updated})


@_enforce_page_auth
def sequence_analytics_api(request):
    campaign_id = _clean_value(request.GET.get("campaign_id"))
    campaigns = EmailSequenceCampaign.objects.filter(is_automation=False).order_by("-updated_at")
    if campaign_id:
        if not campaign_id.isdigit():
            return JsonResponse({"ok": False, "message": "Invalid campaign id."}, status=400)
        campaigns = campaigns.filter(id=int(campaign_id))
    campaign = campaigns.first()
    if not campaign:
        return JsonResponse({"ok": False, "message": "Campaign not found."}, status=404)

    sent = campaign.events.filter(event_type=EmailSequenceEvent.TYPE_SENT).count()
    opened = campaign.events.filter(event_type=EmailSequenceEvent.TYPE_OPENED).count()
    clicked = campaign.events.filter(event_type=EmailSequenceEvent.TYPE_CLICKED).count()
    replied = campaign.events.filter(event_type=EmailSequenceEvent.TYPE_REPLIED).count()
    applied = campaign.events.filter(event_type=EmailSequenceEvent.TYPE_APPLIED).count()

    variant_rows = []
    variants = EmailSequenceStepVariant.objects.select_related("step").filter(step__campaign=campaign).order_by(
        "step__step_number", "variant_key"
    )
    for variant in variants:
        sent_count = variant.sent_count or 0
        variant_rows.append(
            {
                "step_number": variant.step.step_number,
                "variant_key": variant.variant_key,
                "sent": sent_count,
                "opens": variant.open_count or 0,
                "clicks": variant.click_count or 0,
                "replies": variant.reply_count or 0,
                "open_rate": round(((variant.open_count or 0) / sent_count) * 100, 2) if sent_count else 0.0,
                "click_rate": round(((variant.click_count or 0) / sent_count) * 100, 2) if sent_count else 0.0,
                "reply_rate": round(((variant.reply_count or 0) / sent_count) * 100, 2) if sent_count else 0.0,
            }
        )

    return JsonResponse(
        {
            "ok": True,
            "campaign_id": campaign.id,
            "status": campaign.status,
            "advanced_mode": campaign.advanced_mode,
            "totals": {
                "sent": sent,
                "opened": opened,
                "clicked": clicked,
                "replied": replied,
                "applied": applied,
                "open_rate": round((opened / sent) * 100, 2) if sent else 0.0,
                "click_rate": round((clicked / sent) * 100, 2) if sent else 0.0,
                "reply_rate": round((replied / sent) * 100, 2) if sent else 0.0,
            },
            "variants": variant_rows,
        }
    )


@csrf_exempt
@require_POST
@_enforce_write_auth
def create_contact(request):
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "message": "Invalid request payload."}, status=400)

    email = _clean_value(payload.get("email")).lower()
    if not email:
        return JsonResponse({"ok": False, "message": "Email is required."}, status=400)

    try:
        validate_email(email)
    except ValidationError:
        return JsonResponse({"ok": False, "message": "Please enter a valid email address."}, status=400)

    contact_type = _normalize_contact_type(payload.get("contact_type") or payload.get("candidate_type") or payload.get("type"))
    if not contact_type:
        contact_type = _infer_contact_type(payload.get("company"))

    existing = Contact.objects.filter(email=email).first()
    if existing:
        return JsonResponse({"ok": False, "message": "This email already exists. Use a different email address."}, status=400)

    email_type_error = _validate_contact_email_type(email, contact_type)
    if email_type_error:
        return JsonResponse({"ok": False, "message": email_type_error}, status=400)

    city = _clean_value(payload.get("city"))
    state = _clean_value(payload.get("state"))
    if not city and not state:
        city, state = _split_location_parts(payload.get("location"))

    company_value = _clean_value(
        payload.get("company")
        or payload.get("organization")
        or payload.get("organization_name")
        or payload.get("org_name")
    )
    title_value = _clean_value(payload.get("title") or payload.get("job_title"))
    if contact_type == Contact.TYPE_RECRUITER:
        if not company_value and title_value:
            company_value = title_value
        title_value = ""
    else:
        if not title_value and company_value:
            title_value = company_value
        company_value = ""

    contact = Contact.objects.create(
        email=email,
        first_name=_clean_value(payload.get("first_name")),
        last_name=_clean_value(payload.get("last_name")),
        contact_type=contact_type,
        phone=_clean_value(payload.get("phone")),
        city=city,
        state=state,
        company=company_value,
        title=title_value,
    )
    return JsonResponse(
        {
            "ok": True,
            "message": "Contact created successfully.",
            "contact": {
                "id": contact.id,
                "email": contact.email,
                "first_name": contact.first_name,
                "last_name": contact.last_name,
            },
        }
    )


@require_GET
@_enforce_page_auth
def validate_contact_email(request):
    email = _clean_value(request.GET.get("email")).lower()
    contact_type = _normalize_contact_type(request.GET.get("contact_type") or request.GET.get("candidate_type") or request.GET.get("type"))
    if not contact_type:
        contact_type = Contact.TYPE_JOBSEEKER

    if not email:
        return JsonResponse({"ok": True, "valid": False, "message": "Please enter an email address."})

    try:
        validate_email(email)
    except ValidationError:
        return JsonResponse({"ok": True, "valid": False, "message": "Please enter a valid email address."})

    existing = Contact.objects.filter(email=email).first()
    if existing:
        return JsonResponse(
            {
                "ok": True,
                "valid": False,
                "exists": True,
                "message": "This email already exists. Use a different email address.",
            }
        )

    email_type_error = _validate_contact_email_type(email, contact_type)
    if email_type_error:
        return JsonResponse(
            {
                "ok": True,
                "valid": False,
                "exists": False,
                "message": email_type_error,
            }
        )

    return JsonResponse({"ok": True, "valid": True, "exists": False, "message": ""})


@require_POST
@_enforce_write_auth
def delete_contacts(request):
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "message": "Invalid request payload."}, status=400)

    ids = payload.get("ids")
    if not isinstance(ids, list) or not ids:
        return JsonResponse({"ok": False, "message": "No contacts selected."}, status=400)

    valid_ids = [int(contact_id) for contact_id in ids if str(contact_id).isdigit()]
    if not valid_ids:
        return JsonResponse({"ok": False, "message": "No valid contact ids provided."}, status=400)

    deleted_count, _ = Contact.objects.filter(id__in=valid_ids).delete()
    return JsonResponse(
        {
            "ok": True,
            "message": f"Deleted {deleted_count} contact(s).",
            "deleted": deleted_count,
        }
    )


def _read_import_dataframe(uploaded_file):
    extension = os.path.splitext(uploaded_file.name)[1].lower()
    if extension == ".csv":
        return pd.read_csv(uploaded_file, dtype=str, keep_default_na=False)
    if extension in {".xlsx", ".xls"}:
        return pd.read_excel(uploaded_file, dtype=str, keep_default_na=False)
    raise ValueError("Unsupported file type. Please upload CSV, XLS, or XLSX.")


def _pick_column(columns, choices):
    lookup = {str(col).strip().lower(): col for col in columns}
    for choice in choices:
        if choice in lookup:
            return lookup[choice]
    return None


def _clean_value(value):
    if value is None:
        return ""
    return str(value).strip()


def _split_location_parts(location_value):
    parts = [_clean_value(part) for part in _clean_value(location_value).split(",") if _clean_value(part)]
    city = parts[0] if len(parts) > 0 else ""
    state = parts[1] if len(parts) > 1 else ""
    return city, state


def _normalize_contact_type(raw_value):
    value = _clean_value(raw_value).lower()
    if value in {"jobseeker", "job seeker", "candidate", "candidate type", "candidate_type", "talent", "client"}:
        return Contact.TYPE_JOBSEEKER
    if value in {"recruiter", "employer", "hiring", "company", "hr"}:
        return Contact.TYPE_RECRUITER
    return ""


def _is_personal_email_domain(email_value):
    email = _clean_value(email_value).lower()
    if "@" not in email:
        return False
    domain = email.rsplit("@", 1)[-1]
    personal_domains = {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "yahoo.co.in",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "msn.com",
        "icloud.com",
        "me.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
        "mail.com",
        "gmx.com",
        "rediffmail.com",
    }
    return domain in personal_domains


def _validate_contact_email_type(email_value, contact_type):
    if contact_type == Contact.TYPE_JOBSEEKER and not _is_personal_email_domain(email_value):
        return "Jobseekers must use a personal email address."
    if contact_type == Contact.TYPE_RECRUITER and _is_personal_email_domain(email_value):
        return "Recruiters must use a work email address."
    return ""


def _infer_contact_type(company_value):
    return Contact.TYPE_RECRUITER if _clean_value(company_value) else Contact.TYPE_JOBSEEKER


def _mailbox_items_from_queryset(queryset, limit=200):
    items = []
    rows = list(queryset[:limit])
    for row in rows:
        recipient = _split_recipients(row.to_emails)
        to_label = recipient[0] if recipient else "(No recipient)"
        cc_recipients = _split_recipients(row.cc_emails)
        bcc_recipients = _split_recipients(row.bcc_emails)
        snippet_source = _strip_html_text(row.body_html or "")
        snippet = (snippet_source[:96] + "...") if len(snippet_source) > 99 else (snippet_source or "(No preview)")
        time_ref = row.sent_at or row.updated_at or row.created_at
        local_time = timezone.localtime(time_ref) if time_ref else timezone.localtime(timezone.now())
        items.append(
            {
                "id": row.id,
                "to": to_label,
                "subject": row.subject or "(No subject)",
                "snippet": snippet,
                "time": local_time.strftime("%d %b"),
                "is_starred": bool(row.is_starred),
                "status": row.status,
                "to_emails": recipient,
                "cc_emails": cc_recipients,
                "bcc_emails": bcc_recipients,
                "body_html": row.body_html or "",
                "preview_kind": "email",
            }
        )
    return items


def _mail_hub_counts():
    return {
        "sent": OutboundEmail.objects.filter(status=OutboundEmail.STATUS_SENT).count(),
        "failed": EmailSequenceQueue.objects.filter(status=EmailSequenceQueue.STATUS_FAILED).count(),
        "draft": OutboundEmail.objects.filter(status=OutboundEmail.STATUS_DRAFT).count(),
        "reply": EmailSequenceEvent.objects.filter(event_type=EmailSequenceEvent.TYPE_REPLIED).count(),
    }


def _mail_hub_items(tab, limit=200):
    kind = _clean_value(tab).lower() or "sent"
    if kind == "draft":
        return _mailbox_items_from_queryset(
            OutboundEmail.objects.filter(status=OutboundEmail.STATUS_DRAFT, is_archived=False).order_by("-updated_at"),
            limit=limit,
        )
    if kind == "failed":
        rows = list(
            EmailSequenceQueue.objects.filter(status=EmailSequenceQueue.STATUS_FAILED)
            .select_related("recipient", "recipient__contact")
            .order_by("-updated_at")[:limit]
        )
        items = []
        for row in rows:
            contact_email = ""
            if getattr(row, "recipient", None) and getattr(row.recipient, "contact", None):
                contact_email = _clean_value(row.recipient.contact.email)
            to_label = contact_email or "(Unknown recipient)"
            subject = f"Step {int(row.step_number or 0)} delivery failed"
            snippet = _clean_value(row.error_message) or "Delivery failed."
            time_ref = row.updated_at or row.created_at or timezone.now()
            local_time = timezone.localtime(time_ref)
            items.append(
                {
                    "id": f"failed-{row.id}",
                    "to": to_label,
                    "subject": subject,
                    "snippet": snippet,
                    "time": local_time.strftime("%d %b"),
                    "is_starred": False,
                    "status": "failed",
                    "to_emails": [],
                    "cc_emails": [],
                    "bcc_emails": [],
                    "body_html": (
                        "<div style='padding:18px;border-radius:18px;background:#fff7fb;border:1px solid #f2d7e6;'>"
                        "<p style='margin:0 0 10px;font-weight:700;color:#7a0049;'>Delivery failed</p>"
                        f"<p style='margin:0;color:#5b6373;line-height:1.6;'>{escape(snippet)}</p>"
                        "</div>"
                    ),
                    "preview_kind": "failure",
                }
            )
        return items
    if kind == "reply":
        rows = list(
            EmailSequenceEvent.objects.filter(event_type=EmailSequenceEvent.TYPE_REPLIED)
            .select_related("recipient", "recipient__contact", "outbound_email")
            .order_by("-event_time", "-id")[:limit]
        )
        items = []
        for row in rows:
            contact = None
            if getattr(row, "recipient", None):
                contact = getattr(row.recipient, "contact", None)

            contact_email = _clean_value(getattr(contact, "email", ""))
            first_name = _clean_value(getattr(contact, "first_name", ""))
            last_name = _clean_value(getattr(contact, "last_name", ""))
            full_name = " ".join(part for part in [first_name, last_name] if part).strip()
            reply_name = _clean_value((row.metadata or {}).get("from_name"))
            sender_name = reply_name or full_name
            if sender_name and contact_email:
                to_label = f"{sender_name} ({contact_email})"
            else:
                to_label = sender_name or contact_email or "(Unknown sender)"

            reply_subject = _clean_value((row.metadata or {}).get("reply_subject"))
            outbound_subject = _clean_value(getattr(getattr(row, "outbound_email", None), "subject", ""))
            subject = reply_subject or (f"Re: {outbound_subject}" if outbound_subject else "Reply received")
            reply_snippet = _clean_value((row.metadata or {}).get("reply_snippet"))
            snippet = reply_snippet or "Contact replied to your email sequence."

            time_ref = row.event_time or row.created_at or timezone.now()
            local_time = timezone.localtime(time_ref)
            items.append(
                {
                    "id": f"reply-{row.id}",
                    "to": to_label,
                    "subject": subject,
                    "snippet": snippet,
                    "time": local_time.strftime("%d %b"),
                    "is_starred": False,
                    "status": "reply",
                    "to_emails": [],
                    "cc_emails": [],
                    "bcc_emails": [],
                    "body_html": (
                        "<div style='padding:18px;border-radius:18px;background:#f5f8ff;border:1px solid #d9e4ff;'>"
                        "<p style='margin:0 0 10px;font-weight:700;color:#2446a8;'>Reply received</p>"
                        f"<p style='margin:0;color:#44506a;line-height:1.6;'>{escape(snippet)}</p>"
                        "</div>"
                    ),
                    "preview_kind": "reply",
                }
            )
        return items
    return _mailbox_items_from_queryset(
        OutboundEmail.objects.filter(status=OutboundEmail.STATUS_SENT, is_archived=False).order_by("-sent_at", "-updated_at"),
        limit=limit,
    )


def _sample_mailbox_items(kind):
    all_items = {
        "sent": [
            {"to": "ananya@northbridge.io", "subject": "Follow-up: Product Demo", "snippet": "Sharing the deck and next steps from today.", "time": "10:45 AM"},
            {"to": "team@zenhire.ai", "subject": "Campaign Performance Summary", "snippet": "Open rates improved by 18% this week.", "time": "Yesterday"},
            {"to": "michael@talentgrid.com", "subject": "Interview Slot Confirmation", "snippet": "Confirmed Thursday 3:30 PM IST for the panel.", "time": "Apr 18"},
        ],
        "draft": [
            {"to": "hr@novaworks.com", "subject": "Candidate Introduction", "snippet": "Hi team, sharing a shortlist for your review...", "time": "Edited 8 min ago"},
            {"to": "", "subject": "(No subject)", "snippet": "Draft started from blank template.", "time": "Edited 2 hrs ago"},
            {"to": "ops@lumenlabs.ai", "subject": "Quarterly Hiring Plan", "snippet": "Adding role-wise hiring milestones and owners.", "time": "Apr 19"},
        ],
        "archived": [
            {"to": "support@falayn.com", "subject": "Resolved: SMTP Configuration", "snippet": "Issue closed after DNS updates were applied.", "time": "Apr 17"},
            {"to": "careers@greenfield.in", "subject": "Offer Letter Discussion", "snippet": "Thanks for the update, let's proceed with legal review.", "time": "Apr 16"},
            {"to": "client-success@hiringloop.co", "subject": "Onboarding Checklist", "snippet": "All setup tasks completed and archived for reference.", "time": "Apr 14"},
        ],
        "starred": [
            {"to": "founder@skillforge.io", "subject": "Strategic Partnership Proposal", "snippet": "Flagged for leadership review and response.", "time": "11:20 AM"},
            {"to": "finance@worklattice.com", "subject": "Invoice Clarification", "snippet": "Please confirm tax details before processing.", "time": "Yesterday"},
            {"to": "ceo@brightlane.ai", "subject": "High Priority Candidate", "snippet": "Profile attached with assessment summary.", "time": "Apr 18"},
        ],
    }
    return all_items.get(kind, [])


def _read_json_payload(request):
    try:
        return json.loads(request.body.decode("utf-8")), None
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, JsonResponse({"ok": False, "message": "Invalid request payload."}, status=400)


def _smtp_error_message(error):
    raw_message = _clean_value(str(error))
    lowered = raw_message.lower()

    if _email_transport_mode() == "api":
        if "401" in lowered or "403" in lowered or "unauthorized" in lowered or "forbidden" in lowered:
            message = "Email provider API authentication failed. Verify EMAIL_API_KEY and provider setup."
        elif "429" in lowered or "rate" in lowered:
            message = "Email provider API rate limit reached. Retry with backoff or increase plan limits."
        elif "timed out" in lowered or "network error" in lowered:
            message = "Email provider API network error. Check outbound HTTPS (port 443) and firewall rules."
        else:
            message = "Email provider API send failed. Check provider settings, API key, and sender domain verification."
    else:
        if isinstance(error, smtplib.SMTPAuthenticationError) or "authentication" in lowered:
            message = (
                "SMTP authentication failed. Verify EMAIL_HOST_USER and EMAIL_HOST_PASSWORD "
                "(for Gmail, use a 16-character App Password)."
            )
        elif isinstance(error, smtplib.SMTPConnectError) or "timed out" in lowered or "getaddrinfo failed" in lowered:
            message = "SMTP connection failed. Check EMAIL_HOST, EMAIL_PORT, firewall/network, and TLS/SSL settings."
        elif "starttls" in lowered or "ssl" in lowered or "tls" in lowered:
            message = "SMTP TLS/SSL negotiation failed. Use port 587 with TLS or 465 with SSL."
        else:
            message = "SMTP send failed. Check SMTP host, credentials, and app password."

    if raw_message:
        return f"{message} Details: {raw_message[:180]}"
    return message


def _split_recipients(value):
    if not value:
        return []
    if isinstance(value, list):
        entries = value
    else:
        entries = re.split(r"[,\n;]+", str(value))
    return [str(item).strip().lower() for item in entries if str(item).strip()]


def _validate_recipient_list(items, label):
    invalid = []
    for email in items:
        try:
            validate_email(email)
        except ValidationError:
            invalid.append(email)
    if invalid:
        return f"Invalid {label} email address: {invalid[0]}"
    return ""


def _clean_email_attachments(raw_attachments):
    if raw_attachments is None or raw_attachments == "":
        return [], ""
    if not isinstance(raw_attachments, list):
        return [], "Attachments payload must be a list."

    max_count = max(int(getattr(settings, "EMAIL_ATTACHMENT_MAX_COUNT", 10) or 10), 1)
    max_file_bytes = max(int(getattr(settings, "EMAIL_ATTACHMENT_MAX_FILE_BYTES", 15 * 1024 * 1024) or (15 * 1024 * 1024)), 1)
    max_total_bytes = max(int(getattr(settings, "EMAIL_ATTACHMENT_MAX_TOTAL_BYTES", 40 * 1024 * 1024) or (40 * 1024 * 1024)), 1)

    if len(raw_attachments) > max_count:
        return [], f"You can upload up to {max_count} attachments."

    cleaned = []
    total_bytes = 0
    for index, item in enumerate(raw_attachments, start=1):
        if not isinstance(item, dict):
            return [], f"Attachment #{index} is invalid."

        file_name = os.path.basename(_clean_value(item.get("name")) or f"attachment-{index}")
        if not file_name:
            file_name = f"attachment-{index}"
        file_name = file_name.replace("\\", "_").replace("/", "_")[:180]

        content_type = _clean_value(item.get("content_type")) or "application/octet-stream"
        if len(content_type) > 120:
            content_type = content_type[:120]

        data_b64 = _clean_value(item.get("data_base64"))
        if not data_b64:
            return [], f"Attachment '{file_name}' is empty."
        if "base64," in data_b64:
            data_b64 = data_b64.split("base64,", 1)[1].strip()

        try:
            content_bytes = base64.b64decode(data_b64, validate=True)
        except (binascii.Error, ValueError):
            return [], f"Attachment '{file_name}' is not valid base64 data."

        size_bytes = len(content_bytes)
        if size_bytes <= 0:
            return [], f"Attachment '{file_name}' is empty."
        if size_bytes > max_file_bytes:
            return [], f"Attachment '{file_name}' exceeds {max_file_bytes // (1024 * 1024)} MB."

        total_bytes += size_bytes
        if total_bytes > max_total_bytes:
            return [], f"Total attachment size exceeds {max_total_bytes // (1024 * 1024)} MB."

        cleaned.append(
            {
                "name": file_name,
                "content_type": content_type,
                "content_bytes": content_bytes,
            }
        )

    return cleaned, ""


def _clean_email_payload(payload, require_to):
    to_emails = _split_recipients(payload.get("to"))
    cc_emails = _split_recipients(payload.get("cc"))
    bcc_emails = _split_recipients(payload.get("bcc"))

    if require_to and not to_emails:
        return {}, "At least one recipient is required."

    for label, items in (("To", to_emails), ("Cc", cc_emails), ("Bcc", bcc_emails)):
        message = _validate_recipient_list(items, label)
        if message:
            return {}, message
    attachments, attachment_error = _clean_email_attachments(payload.get("attachments"))
    if attachment_error:
        return {}, attachment_error

    return {
        "to_emails": to_emails,
        "cc_emails": cc_emails,
        "bcc_emails": bcc_emails,
        "subject": _clean_value(payload.get("subject")),
        "body_html": _clean_value(payload.get("body_html")),
        "attachments": attachments,
    }, ""


def _serialize_recipients(emails):
    return ",".join(emails)


def _strip_html_text(content):
    return strip_tags(content or "")


def _tracking_pixel_response():
    # 1x1 transparent GIF.
    pixel_bytes = (
        b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!"
        b"\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00"
        b"\x00\x02\x02D\x01\x00;"
    )
    response = HttpResponse(pixel_bytes, content_type="image/gif")
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    return response


def _resolve_site_base_url(request=None):
    configured = _clean_value(getattr(settings, "SITE_BASE_URL", "")).rstrip("/")
    if configured:
        return configured
    if request is not None:
        return request.build_absolute_uri("/").rstrip("/")
    return ""


def _build_unsubscribe_url(request, email):
    path = _build_unsubscribe_path(email)
    base_url = _resolve_site_base_url(request=request)
    if base_url:
        return f"{base_url}{path}"
    return path


def _build_unsubscribe_url_for_email(email, request=None):
    base_url = _resolve_site_base_url(request=request)
    path = _build_unsubscribe_path(email)
    if base_url:
        return f"{base_url}{path}"
    fallback_from = _clean_value(getattr(settings, "DEFAULT_FROM_EMAIL", "")) or _clean_value(
        getattr(settings, "EMAIL_HOST_USER", "")
    )
    if fallback_from:
        return f"mailto:{fallback_from}?subject={quote('unsubscribe')}"
    return path


def _build_subscribe_url_for_email(email, request=None):
    base_url = _resolve_site_base_url(request=request)
    path = _build_subscribe_path(email)
    if base_url:
        return f"{base_url}{path}"
    fallback_from = _clean_value(getattr(settings, "DEFAULT_FROM_EMAIL", "")) or _clean_value(
        getattr(settings, "EMAIL_HOST_USER", "")
    )
    if fallback_from:
        return f"mailto:{fallback_from}?subject={quote('subscribe')}"
    return path


def _absolute_app_url(path, request=None):
    base_url = _resolve_site_base_url(request=request)
    if base_url:
        if path.startswith("/"):
            return f"{base_url}{path}"
        return f"{base_url}/{path}"
    return path


def _build_unsubscribe_path(email):
    token = signer.sign(email.lower())
    path = reverse("unsubscribe_contact")
    return f"{path}?email={email}&token={token}"


def _build_subscribe_path(email):
    token = signer.sign(email.lower())
    path = reverse("subscribe_contact")
    return f"{path}?email={email}&token={token}"


def _append_unsubscribe_footer(body_html, unsubscribe_url, subscribe_url=""):
    subscribe_link = _clean_value(subscribe_url)
    if not subscribe_link:
        # Fallback to a route match if we can derive it from unsubscribe URL.
        subscribe_link = (unsubscribe_url or "").replace("/mail/unsubscribe/", "/mail/subscribe/")
    if _gmail_primary_mode_enabled():
        return (
            f"{body_html}"
            f"<p>If you don't want these emails, unsubscribe: "
            f"<a href='{unsubscribe_url}'>{unsubscribe_url}</a>."
            f" Want emails again? Subscribe: <a href='{subscribe_link}'>{subscribe_link}</a></p>"
        )
    footer = (
        "<hr style='margin-top:20px;border:0;border-top:1px solid #eee;'>"
        f"<p style='font-size:12px;color:#666;'>No longer want these emails? "
        f"<a href='{unsubscribe_url}'>Unsubscribe</a> | "
        f"<a href='{subscribe_link}'>Subscribe again</a>.</p>"
    )
    return f"{body_html}{footer}"


def _rewrite_links_for_tracking(body_html, outbound_email_id, request=None):
    if not body_html:
        return body_html

    pattern = re.compile(r'href=(["\'])(.*?)\1', re.IGNORECASE)

    def _replace(match):
        quote_char = match.group(1)
        target = (match.group(2) or "").strip()
        lowered = target.lower()
        if (
            not target
            or lowered.startswith("#")
            or lowered.startswith("mailto:")
            or lowered.startswith("tel:")
            or lowered.startswith("javascript:")
            or target.startswith("{{")
        ):
            return match.group(0)
        token = signing.dumps(
            {"m": outbound_email_id, "u": target},
            salt="falayn-click",
        )
        tracked_url = _absolute_app_url(f"{reverse('track_click')}?t={quote(token)}", request=request)
        return f'href={quote_char}{tracked_url}{quote_char}'

    return pattern.sub(_replace, body_html)


def _append_open_tracking_pixel(body_html, outbound_email_id, request=None):
    token = signing.dumps({"m": outbound_email_id}, salt="falayn-open")
    pixel_url = _absolute_app_url(f"{reverse('track_open')}?t={quote(token)}", request=request)
    pixel = (
        f"<img src='{pixel_url}' width='1' height='1' alt='' "
        "style='display:block;border:0;outline:0;width:1px;height:1px;'/>"
    )
    return f"{body_html}{pixel}"


def _apply_tracking(body_html, outbound_email_id, request=None):
    if _gmail_primary_mode_enabled():
        return body_html
    base_url = _resolve_site_base_url(request=request)
    if not base_url:
        return body_html
    with_tracked_links = _rewrite_links_for_tracking(body_html, outbound_email_id, request=request)
    return _append_open_tracking_pixel(with_tracked_links, outbound_email_id, request=request)


def _gmail_primary_mode_enabled():
    return bool(getattr(settings, "GMAIL_PRIMARY_MODE", False))


def _filter_suppressed_recipients(emails):
    if not emails:
        return [], []

    contacts = Contact.objects.filter(email__in=emails)
    suppressed_map = {
        item.email.lower(): ("unsubscribed" if item.is_unsubscribed else "bounced")
        for item in contacts
        if item.is_unsubscribed or item.is_bounced
    }

    allowed = []
    suppressed_reasons = set()
    for email in emails:
        reason = suppressed_map.get(email.lower())
        if reason:
            suppressed_reasons.add(reason)
            continue
        allowed.append(email)

    return allowed, sorted(suppressed_reasons)


def _clean_sequence_payload(payload):
    select_mode = _clean_value(payload.get("select_mode")).lower() or EmailSequenceCampaign.SELECT_MODE_SELECTED
    if select_mode not in {EmailSequenceCampaign.SELECT_MODE_ALL, EmailSequenceCampaign.SELECT_MODE_SELECTED}:
        return {}, "Invalid contact selection mode."

    contact_ids = payload.get("contact_ids") or []
    if not isinstance(contact_ids, list):
        return {}, "Invalid contact_ids format."
    cleaned_contact_ids = [int(item) for item in contact_ids if str(item).isdigit()]
    if select_mode == EmailSequenceCampaign.SELECT_MODE_SELECTED and not cleaned_contact_ids:
        return {}, "Select at least one contact."

    template_key = _clean_value(payload.get("template_key")) or "blank"
    sender_name = _clean_value(payload.get("sender_name"))
    sender_email = _clean_value(payload.get("sender_email")).lower()
    if not sender_name:
        return {}, "Sender name is required."
    if not sender_email:
        return {}, "Sender email is required."
    try:
        validate_email(sender_email)
    except ValidationError:
        return {}, "Sender email is invalid."

    schedule_type = _clean_value(payload.get("schedule_type")).lower() or EmailSequenceCampaign.SCHEDULE_NOW
    if schedule_type not in {EmailSequenceCampaign.SCHEDULE_NOW, EmailSequenceCampaign.SCHEDULE_LATER}:
        return {}, "Invalid schedule type."

    scheduled_at = None
    if schedule_type == EmailSequenceCampaign.SCHEDULE_LATER:
        raw_scheduled_at = _clean_value(payload.get("scheduled_at"))
        if not raw_scheduled_at:
            return {}, "Scheduled date/time is required."
        try:
            scheduled_at = timezone.datetime.fromisoformat(raw_scheduled_at)
            if timezone.is_naive(scheduled_at):
                scheduled_at = timezone.make_aware(scheduled_at, timezone.get_current_timezone())
        except Exception:
            return {}, "Invalid scheduled date/time."

    try:
        daily_limit = int(payload.get("daily_limit", 120))
    except (TypeError, ValueError):
        return {}, "Daily limit must be a number."
    if daily_limit < 0:
        return {}, "Daily limit cannot be negative."

    include_unsubscribe = bool(payload.get("include_unsubscribe", True))
    if not include_unsubscribe:
        return {}, "Unsubscribe must stay enabled for outreach."

    advanced_mode = bool(payload.get("advanced_mode", False))
    weekdays_only = bool(payload.get("weekdays_only", False))
    try:
        preferred_send_hour = int(payload.get("preferred_send_hour", 10))
        preferred_send_minute = int(payload.get("preferred_send_minute", 0))
    except (TypeError, ValueError):
        return {}, "Preferred send time is invalid."
    if preferred_send_hour < 0 or preferred_send_hour > 23:
        return {}, "Preferred send hour must be between 0 and 23."
    if preferred_send_minute < 0 or preferred_send_minute > 59:
        return {}, "Preferred send minute must be between 0 and 59."
    try:
        ab_test_sample_size = int(payload.get("ab_test_sample_size", 40))
    except (TypeError, ValueError):
        return {}, "A/B sample size must be a number."
    if ab_test_sample_size < 2:
        ab_test_sample_size = 2

    raw_steps = payload.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        return {}, "At least one sequence step is required."
    if len(raw_steps) > int(getattr(settings, "SEQUENCE_MAX_TOUCHES", 5)):
        return {}, "Too many sequence touches."

    cleaned_steps = []
    for idx, step in enumerate(raw_steps, start=1):
        if not isinstance(step, dict):
            return {}, "Invalid step payload."
        try:
            delay_days = int(step.get("delay_days", 0))
        except (TypeError, ValueError):
            return {}, f"Invalid delay for step {idx}."
        if idx == 1 and delay_days != 0:
            return {}, "First step delay must be 0."
        if idx > 1:
            min_gap = 1
            max_gap = max(int(getattr(settings, "MAX_FOLLOWUP_GAP_DAYS", 3650)), 3650)
            if delay_days < min_gap or delay_days > max_gap:
                return {}, f"Follow-up delay for step {idx} must be between {min_gap} and {max_gap} days."

        subject = _clean_value(step.get("subject"))
        body_html = _clean_value(step.get("body_html"))
        if not subject or not body_html:
            return {}, f"Step {idx} subject and body are required."

        condition_payload = step.get("condition") if isinstance(step.get("condition"), dict) else {}
        condition_type = _clean_value(condition_payload.get("type")).lower() or EmailSequenceStep.CONDITION_ALWAYS
        valid_condition_types = {item[0] for item in EmailSequenceStep.CONDITION_CHOICES}
        if condition_type not in valid_condition_types:
            return {}, f"Invalid condition type for step {idx}."
        try:
            condition_wait_value = int(condition_payload.get("wait_value", 0))
        except (TypeError, ValueError):
            return {}, f"Invalid condition wait value for step {idx}."
        condition_wait_value = max(condition_wait_value, 0)
        condition_wait_unit = _clean_value(condition_payload.get("wait_unit")).lower() or "days"
        if condition_wait_unit not in {"minutes", "hours", "days", "weeks"}:
            return {}, f"Invalid condition wait unit for step {idx}."
        on_true_action = _clean_value(condition_payload.get("on_true_action")).lower() or EmailSequenceStep.ACTION_NEXT
        on_false_action = _clean_value(condition_payload.get("on_false_action")).lower() or EmailSequenceStep.ACTION_NEXT
        valid_actions = {item[0] for item in EmailSequenceStep.ACTION_CHOICES}
        if on_true_action not in valid_actions or on_false_action not in valid_actions:
            return {}, f"Invalid condition action for step {idx}."
        try:
            max_resends = int(condition_payload.get("max_resends", 0))
            resend_delay_value = int(condition_payload.get("resend_delay_value", 1))
        except (TypeError, ValueError):
            return {}, f"Invalid resend settings for step {idx}."
        max_resends = max(max_resends, 0)
        resend_delay_value = max(resend_delay_value, 1)
        resend_delay_unit = _clean_value(condition_payload.get("resend_delay_unit")).lower() or "days"
        if resend_delay_unit not in {"minutes", "hours", "days", "weeks"}:
            return {}, f"Invalid resend delay unit for step {idx}."

        ab_enabled = bool(step.get("ab_enabled", False))
        raw_variants = step.get("variants") if isinstance(step.get("variants"), list) else []
        cleaned_variants = []
        if ab_enabled:
            if len(raw_variants) < 2:
                return {}, f"Step {idx} A/B test needs at least 2 variants."
            total_weight = 0
            seen_keys = set()
            for variant in raw_variants:
                if not isinstance(variant, dict):
                    return {}, f"Invalid variant payload for step {idx}."
                variant_key = (_clean_value(variant.get("variant_key")) or "").upper()
                if not variant_key:
                    return {}, f"Variant key is required for step {idx}."
                if variant_key in seen_keys:
                    return {}, f"Duplicate variant key '{variant_key}' in step {idx}."
                seen_keys.add(variant_key)
                variant_subject = _clean_value(variant.get("subject"))
                variant_body_html = _clean_value(variant.get("body_html"))
                if not variant_subject or not variant_body_html:
                    return {}, f"Variant subject/body required in step {idx}."
                try:
                    variant_weight = int(variant.get("weight", 50))
                except (TypeError, ValueError):
                    return {}, f"Invalid variant weight in step {idx}."
                variant_weight = max(variant_weight, 1)
                total_weight += variant_weight
                cleaned_variants.append(
                    {
                        "variant_key": variant_key,
                        "subject": variant_subject,
                        "body_html": variant_body_html,
                        "weight": variant_weight,
                    }
                )
            if total_weight <= 0:
                return {}, f"Variant weights must be positive in step {idx}."

        cleaned_steps.append(
            {
                "delay_days": delay_days,
                "subject": subject,
                "body_html": body_html,
                "condition_type": condition_type,
                "condition_wait_value": condition_wait_value,
                "condition_wait_unit": condition_wait_unit,
                "on_true_action": on_true_action,
                "on_false_action": on_false_action,
                "max_resends": max_resends,
                "resend_delay_value": resend_delay_value,
                "resend_delay_unit": resend_delay_unit,
                "ab_enabled": ab_enabled,
                "variants": cleaned_variants,
            }
        )

    return {
        "select_mode": select_mode,
        "contact_ids": cleaned_contact_ids,
        "template_key": template_key,
        "sender_name": sender_name,
        "sender_email": sender_email,
        "schedule_type": schedule_type,
        "scheduled_at": scheduled_at,
        "daily_limit": daily_limit,
        "include_unsubscribe": include_unsubscribe,
        "advanced_mode": advanced_mode,
        "weekdays_only": weekdays_only,
        "preferred_send_hour": preferred_send_hour,
        "preferred_send_minute": preferred_send_minute,
        "ab_test_sample_size": ab_test_sample_size,
        "steps": cleaned_steps,
    }, ""


def _resolve_sequence_contacts(select_mode, contact_ids):
    if select_mode == EmailSequenceCampaign.SELECT_MODE_ALL:
        return list(Contact.objects.all().order_by("id"))
    return list(Contact.objects.filter(id__in=contact_ids).order_by("id"))


def _personalize_html(template_html, contact):
    first = contact.first_name or "there"
    last = contact.last_name or ""
    company = contact.company or "your team"
    return (
        template_html.replace("[First Name]", first)
        .replace("[Last Name]", last)
        .replace("[Company]", company)
    )


def _send_sequence_first_step(campaign, first_step):
    if not _smtp_sequence_ready():
        return 0, campaign.recipients.count()

    today = timezone.localdate()
    already_sent_today = OutboundEmail.objects.filter(
        status=OutboundEmail.STATUS_SENT,
        sent_at__date=today,
    ).count()
    max_daily = campaign.daily_limit
    if int(getattr(campaign, "daily_limit", 0) or 0) > 0:
        remaining = max(max_daily - already_sent_today, 0)
        if remaining <= 0:
            return 0, campaign.recipients.count()

    recipients_qs = campaign.recipients.filter(status=EmailSequenceRecipient.STATUS_PENDING).select_related("contact")
    sent = 0
    skipped = 0
    from_email = _resolve_campaign_from_email(campaign)

    for recipient in recipients_qs:
        if sent >= remaining:
            skipped += 1
            continue

        if campaign.stop_on_reply and recipient.has_replied:
            recipient.status = EmailSequenceRecipient.STATUS_SUPPRESSED
            recipient.suppression_reason = "replied"
            recipient.next_send_at = None
            recipient.save(update_fields=["status", "suppression_reason", "next_send_at", "updated_at"])
            skipped += 1
            continue
        if _suppress_recipient_if_needed(recipient):
            skipped += 1
            continue

        contact = recipient.contact
        unsubscribe_url = _build_unsubscribe_url_for_email(contact.email)
        subscribe_url = _build_subscribe_url_for_email(contact.email)
        personalized_body = _personalize_html(first_step.body_html, contact)
        base_html = _append_unsubscribe_footer(personalized_body, unsubscribe_url, subscribe_url)
        subject = _personalize_html(first_step.subject, contact)
        outbound = OutboundEmail.objects.create(
            to_emails=contact.email,
            subject=subject,
            body_html=base_html,
            status=OutboundEmail.STATUS_DRAFT,
            campaign=campaign,
            recipient=recipient,
            step_number=1,
        )
        body_html = _apply_tracking(base_html, outbound.id)
        body_text = _strip_html_text(base_html)
        reply_to = _resolve_campaign_reply_to(campaign)

        try:
            _send_email_message(
                subject=subject,
                body_text=body_text,
                body_html=body_html,
                from_email=from_email,
                to=[contact.email],
                reply_to=reply_to,
                headers=_build_message_headers(unsubscribe_url=unsubscribe_url, is_sequence=True),
            )
        except Exception:
            outbound.status = OutboundEmail.STATUS_DRAFT
            outbound.save(update_fields=["status", "updated_at"])
            skipped += 1
            continue

        outbound.body_html = body_html
        outbound.status = OutboundEmail.STATUS_SENT
        outbound.sent_at = timezone.now()
        outbound.save(update_fields=["body_html", "status", "sent_at", "updated_at"])
        _log_sequence_event(
            campaign=campaign,
            recipient=recipient,
            outbound_email=outbound,
            event_type=EmailSequenceEvent.TYPE_SENT,
            step_number=1,
            metadata={},
        )
        recipient.current_step = 1
        recipient.last_sent_at = timezone.now()
        next_step = campaign.steps.filter(step_number=2).first()
        if next_step:
            recipient.status = EmailSequenceRecipient.STATUS_PENDING
            recipient.next_send_at = timezone.now() + timedelta(days=next_step.delay_days)
        else:
            recipient.status = EmailSequenceRecipient.STATUS_SENT
            recipient.next_send_at = None
        recipient.save(update_fields=["status", "current_step", "next_send_at", "last_sent_at", "updated_at"])
        sent += 1

    return sent, skipped


@require_POST
@_enforce_write_auth
def import_contacts(request):
    uploaded_file = request.FILES.get("file")
    if not uploaded_file:
        return JsonResponse({"ok": False, "message": "No file was uploaded."}, status=400)

    import_type = _clean_value(request.POST.get("import_type")).lower()
    if import_type not in {"", "jobseeker", "recruiter", "auto"}:
        return JsonResponse({"ok": False, "message": "Invalid import contact type."}, status=400)
    if not import_type:
        import_type = "auto"

    try:
        dataframe = _read_import_dataframe(uploaded_file)
    except ValueError as error:
        return JsonResponse({"ok": False, "message": str(error)}, status=400)
    except Exception:
        return JsonResponse(
            {"ok": False, "message": "We could not read this file. Please verify the file format."},
            status=400,
        )

    email_col = _pick_column(dataframe.columns, ["email", "email address", "e-mail"])
    if not email_col:
        return JsonResponse(
            {"ok": False, "message": "Missing email column. Add a column named Email and try again."},
            status=400,
        )

    first_name_col = _pick_column(dataframe.columns, ["first name", "firstname", "first_name", "first"])
    last_name_col = _pick_column(dataframe.columns, ["last name", "lastname", "last_name", "last"])
    phone_col = _pick_column(dataframe.columns, ["phone", "phone number", "mobile"])
    city_col = _pick_column(dataframe.columns, ["city", "town", "location city"])
    state_col = _pick_column(dataframe.columns, ["state", "region", "province", "location state"])
    location_col = _pick_column(dataframe.columns, ["location", "city/state", "city, state"])
    company_col = _pick_column(
        dataframe.columns,
        ["company", "organization", "organisation", "organization name", "organization_name", "org name"],
    )
    title_col = _pick_column(dataframe.columns, ["title", "job title", "position", "role"])
    type_col = _pick_column(
        dataframe.columns,
        [
            "type",
            "contact type",
            "contact_type",
            "candidate type",
            "candidate_type",
        ],
    )

    total_rows = 0
    created_count = 0
    updated_count = 0
    skipped_count = 0
    errors = []

    for index, row in dataframe.iterrows():
        total_rows += 1
        email = _clean_value(row.get(email_col)).lower()
        if not email:
            skipped_count += 1
            errors.append(f"Row {index + 2}: Missing email.")
            continue

        try:
            validate_email(email)
        except ValidationError:
            skipped_count += 1
            errors.append(f"Row {index + 2}: Invalid email '{email}'.")
            continue

        if Contact.objects.filter(email=email).exists():
            skipped_count += 1
            errors.append(f"Row {index + 2}: Email '{email}' already exists.")
            continue

        defaults = {
            "first_name": _clean_value(row.get(first_name_col)) if first_name_col else "",
            "last_name": _clean_value(row.get(last_name_col)) if last_name_col else "",
            "phone": _clean_value(row.get(phone_col)) if phone_col else "",
        }

        city_value = _clean_value(row.get(city_col)) if city_col else ""
        state_value = _clean_value(row.get(state_col)) if state_col else ""
        if not (city_value or state_value) and location_col:
            city_value, state_value = _split_location_parts(row.get(location_col))
        defaults["city"] = city_value
        defaults["state"] = state_value

        company_value = _clean_value(row.get(company_col)) if company_col else ""
        title_value = _clean_value(row.get(title_col)) if title_col else ""

        csv_contact_type = _normalize_contact_type(row.get(type_col)) if type_col else ""
        if csv_contact_type:
            contact_type = csv_contact_type
        elif import_type in {Contact.TYPE_JOBSEEKER, Contact.TYPE_RECRUITER}:
            contact_type = import_type
        else:
            contact_type = _infer_contact_type(company_value)

        if contact_type == Contact.TYPE_RECRUITER:
            if not company_value and title_value:
                company_value = title_value
            title_value = ""
        else:
            if not title_value and company_value:
                title_value = company_value
            company_value = ""

        email_type_error = _validate_contact_email_type(email, contact_type)
        if email_type_error:
            skipped_count += 1
            errors.append(f"Row {index + 2}: {email_type_error}")
            continue

        defaults["company"] = company_value
        defaults["title"] = title_value
        defaults["contact_type"] = contact_type

        Contact.objects.create(email=email, **defaults)
        created_count += 1

    message = f"Import finished. Created {created_count}, updated {updated_count}, skipped {skipped_count}."
    return JsonResponse(
        {
            "ok": True,
            "message": message,
            "summary": {
                "total_rows": total_rows,
                "created": created_count,
                "updated": updated_count,
                "skipped": skipped_count,
            },
            "errors": errors[:20],
        }
    )



