import re

TEMPLATE_CANVAS_WIDTH = 600
TEMPLATE_CANVAS_MIN_HEIGHT = 730


def _extract_body_html(html: str) -> str:
    if not html:
        return ""

    cleaned = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<style\b[^>]*>.*?</style>", "", cleaned, flags=re.IGNORECASE | re.DOTALL)
    match = re.search(r"<body\b[^>]*>(.*)</body>", cleaned, flags=re.IGNORECASE | re.DOTALL)
    if match:
        return match.group(1).strip()
    return cleaned.strip()


def _strip_outer_canvas(body_html: str) -> str:
    if not body_html:
        return ""

    content = body_html.lstrip()
    opening_match = re.match(r"<table\b([^>]*)>", content, flags=re.IGNORECASE | re.DOTALL)
    if not opening_match:
        return body_html

    attrs = opening_match.group(1)
    is_full_width = bool(
        re.search(r"\bwidth\s*=\s*['\"]100%['\"]", attrs, flags=re.IGNORECASE)
        or re.search(r"\bwidth\s*:\s*100%", attrs, flags=re.IGNORECASE)
    )
    if not is_full_width:
        return body_html

    attrs = re.sub(r"\sbgcolor\s*=\s*(['\"]).*?\1", "", attrs, flags=re.IGNORECASE | re.DOTALL)

    style_match = re.search(r"style\s*=\s*(['\"])(.*?)\1", attrs, flags=re.IGNORECASE | re.DOTALL)
    if style_match:
        quote = style_match.group(1)
        style_value = style_match.group(2)
        kept_parts = []
        for part in style_value.split(";"):
            chunk = part.strip()
            if not chunk or ":" not in chunk:
                continue
            prop, value = chunk.split(":", 1)
            prop_name = prop.strip().lower()
            if prop_name in {"background", "background-color", "padding"} or prop_name.startswith("padding-"):
                continue
            kept_parts.append(f"{prop.strip()}:{value.strip()}")

        if kept_parts:
            new_style = ";".join(kept_parts) + ";"
            attrs = attrs[: style_match.start()] + f'style={quote}{new_style}{quote}' + attrs[style_match.end() :]
        else:
            attrs = attrs[: style_match.start()] + attrs[style_match.end() :]

    new_opening = f"<table{attrs}>"
    return new_opening + content[opening_match.end() :]


def _normalize_template_canvas(body_html: str) -> str:
    if not body_html:
        return ""

    table_pattern = re.compile(r"<table\b([^>]*)>", flags=re.IGNORECASE | re.DOTALL)
    target_match = None

    for match in table_pattern.finditer(body_html):
        attrs = match.group(1)
        max_width_match = re.search(r"max-width\s*:\s*(\d+)px", attrs, flags=re.IGNORECASE)
        width_match = re.search(r"\bwidth\s*=\s*(['\"]?)(\d+)\1", attrs, flags=re.IGNORECASE)

        max_width_value = int(max_width_match.group(1)) if max_width_match else None
        width_value = int(width_match.group(2)) if width_match else None

        looks_like_canvas = (
            (max_width_value is not None and 420 <= max_width_value <= 900)
            or (width_value is not None and 420 <= width_value <= 900)
        )
        if looks_like_canvas:
            target_match = match
            break

    if not target_match:
        return body_html

    attrs = target_match.group(1)

    def _replace_width_attr(width_match_obj):
        value = int(width_match_obj.group(2))
        if not (420 <= value <= 900):
            return width_match_obj.group(0)
        quote = width_match_obj.group(1) or '"'
        return f'width={quote}{TEMPLATE_CANVAS_WIDTH}{quote}'

    attrs = re.sub(
        r"\bwidth\s*=\s*(['\"]?)(\d+)\1",
        _replace_width_attr,
        attrs,
        count=1,
        flags=re.IGNORECASE,
    )

    style_match = re.search(r"style\s*=\s*(['\"])(.*?)\1", attrs, flags=re.IGNORECASE | re.DOTALL)
    if style_match:
        quote = style_match.group(1)
        style_value = style_match.group(2)
        entries = []
        seen_max_width = False
        seen_min_height = False

        for part in style_value.split(";"):
            chunk = part.strip()
            if not chunk or ":" not in chunk:
                continue
            prop, value = chunk.split(":", 1)
            prop_name = prop.strip().lower()
            normalized_value = value.strip()

            if prop_name == "max-width":
                normalized_value = f"{TEMPLATE_CANVAS_WIDTH}px"
                seen_max_width = True
            elif prop_name == "min-height":
                normalized_value = f"{TEMPLATE_CANVAS_MIN_HEIGHT}px"
                seen_min_height = True

            entries.append(f"{prop.strip()}:{normalized_value}")

        if not seen_max_width:
            entries.append(f"max-width:{TEMPLATE_CANVAS_WIDTH}px")
        if not seen_min_height:
            entries.append(f"min-height:{TEMPLATE_CANVAS_MIN_HEIGHT}px")

        new_style = ";".join(entries) + ";"
        attrs = attrs[: style_match.start()] + f'style={quote}{new_style}{quote}' + attrs[style_match.end() :]
    else:
        attrs = attrs.rstrip() + (
            f' style="max-width:{TEMPLATE_CANVAS_WIDTH}px;min-height:{TEMPLATE_CANVAS_MIN_HEIGHT}px;"'
        )

    new_opening = f"<table{attrs}>"
    return body_html[: target_match.start()] + new_opening + body_html[target_match.end() :]


EMAIL_TEMPLATE_PRESETS = {
    "finbank": {
        "label": "Falayn Welcome Email",
        "subject": "Welcome to Falayn - your account is ready",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#eef3ff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eef3ff;padding:28px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border-radius:20px;overflow:hidden;box-shadow:0 24px 48px rgba(37,99,235,.18);">
              <tr><td style="padding:34px 30px;background:linear-gradient(135deg,#0f172a 0%,#1d4ed8 100%);color:#ffffff;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td>
                  <p style="margin:0;font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:#bfdbfe;">Falayn</p>
                  <h1 style="margin:10px 0 0;font-size:34px;line-height:1.12;">Welcome, [First Name]</h1>
                  <p style="margin:10px 0 0;font-size:15px;line-height:1.7;color:#dbeafe;max-width:480px;">Your account is active and ready. Start building premium email campaigns in minutes.</p>
                </td><td width="94" align="right" style="vertical-align:top;">
                  <div style="width:78px;height:78px;border-radius:18px;background:rgba(255,255,255,.14);text-align:center;line-height:78px;font-size:28px;">F</div>
                </td></tr></table>
              </td></tr>
              <tr><td style="padding:26px 30px;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:14px;">
                  <tr>
                    <td width="33.33%" style="padding:0 8px 0 0;vertical-align:top;"><div style="border:1px solid #dbeafe;border-radius:14px;padding:14px;background:#f8fbff;"><p style="margin:0 0 6px;font-size:13px;font-weight:700;color:#1e3a8a;">Complete Profile</p><p style="margin:0;font-size:12px;color:#475569;line-height:1.6;">Set your brand name and sender details.</p></div></td>
                    <td width="33.33%" style="padding:0 4px;vertical-align:top;"><div style="border:1px solid #dbeafe;border-radius:14px;padding:14px;background:#f8fbff;"><p style="margin:0 0 6px;font-size:13px;font-weight:700;color:#1e3a8a;">Choose Template</p><p style="margin:0;font-size:12px;color:#475569;line-height:1.6;">Pick a modern layout from your gallery.</p></div></td>
                    <td width="33.33%" style="padding:0 0 0 8px;vertical-align:top;"><div style="border:1px solid #dbeafe;border-radius:14px;padding:14px;background:#f8fbff;"><p style="margin:0 0 6px;font-size:13px;font-weight:700;color:#1e3a8a;">Send First Mail</p><p style="margin:0;font-size:12px;color:#475569;line-height:1.6;">Launch your first high-converting email.</p></div></td>
                  </tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:14px auto 0;"><tr><td style="background:#2563eb;border-radius:999px;"><a href="#" style="display:inline-block;padding:12px 24px;color:#ffffff;font-size:14px;font-weight:700;text-decoration:none;">Open Dashboard</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "company_newsletter": {
        "label": "Company Newsletter",
        "subject": "Falayn monthly update",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f7f8fb;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f7f8fb;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="640" cellpadding="0" cellspacing="0" style="width:100%;max-width:640px;background:#ffffff;border:1px solid #e2e8f0;border-radius:18px;overflow:hidden;box-shadow:0 18px 34px rgba(15,23,42,.09);">
              <tr><td style="padding:20px 26px;background:#111827;color:#ffffff;">
                <table role="presentation" width="100%"><tr><td><strong style="font-size:24px;letter-spacing:.01em;">Falayn Bulletin</strong></td><td align="right" style="font-size:12px;color:#93c5fd;">Issue 08</td></tr></table>
              </td></tr>
              <tr><td style="padding:24px 26px;">
                <h2 style="margin:0;font-size:38px;line-height:1.08;color:#0f172a;">What shipped this month</h2>
                <p style="margin:10px 0 20px;font-size:15px;color:#475569;line-height:1.65;">A crisp editorial digest that feels premium and easy to scan.</p>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                  <tr>
                    <td width="50%" style="vertical-align:top;padding:0 8px 0 0;"><div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:14px;padding:16px;"><p style="margin:0;font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:#64748b;">Product</p><h3 style="margin:8px 0 8px;font-size:28px;line-height:1.12;color:#0f172a;">New editor blocks</h3><p style="margin:0;font-size:14px;line-height:1.65;color:#475569;">Compose richer campaigns with modular content sections and cleaner formatting controls.</p></div></td>
                    <td width="50%" style="vertical-align:top;padding:0 0 0 8px;"><div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:14px;padding:16px;"><p style="margin:0;font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:#64748b;">Insights</p><h3 style="margin:8px 0 8px;font-size:28px;line-height:1.12;color:#0f172a;">Open rate +14%</h3><p style="margin:0;font-size:14px;line-height:1.65;color:#475569;">Teams using segmentation and clearer subject strategy saw stronger engagement.</p></div></td>
                  </tr>
                </table>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:16px;"><tr><td style="padding:14px;border-radius:12px;background:#eff6ff;border:1px solid #bfdbfe;color:#1e3a8a;font-size:13px;line-height:1.65;">Want the full changelog and rollout checklist? Reply to this email and we will send it.</td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "appointment_reminder": {
        "label": "Appointment Reminder",
        "subject": "Reminder: your session is coming up",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f5f3ff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f5f3ff;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="560" cellpadding="0" cellspacing="0" style="width:100%;max-width:560px;background:#ffffff;border-radius:18px;overflow:hidden;border:1px solid #ddd6fe;box-shadow:0 20px 40px rgba(109,40,217,.16);">
              <tr><td style="padding:24px 24px 16px;background:linear-gradient(135deg,#6d28d9 0%,#8b5cf6 100%);text-align:center;color:#ffffff;">
                <p style="margin:0;font-size:12px;letter-spacing:.09em;text-transform:uppercase;color:#ede9fe;">Appointment</p>
                <h2 style="margin:10px 0 0;font-size:30px;line-height:1.15;">[Date] at [Time]</h2>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 12px;font-size:14px;line-height:1.7;color:#4c1d95;">Hi [First Name], this is your friendly reminder. We look forward to speaking with you.</p>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#faf5ff;border:1px solid #ddd6fe;border-radius:12px;">
                  <tr><td style="padding:14px;border-bottom:1px solid #e9d5ff;"><strong style="font-size:13px;color:#5b21b6;">Join Link</strong><span style="float:right;font-size:13px;color:#7c3aed;">In dashboard</span></td></tr>
                  <tr><td style="padding:14px;border-bottom:1px solid #e9d5ff;"><strong style="font-size:13px;color:#5b21b6;">Duration</strong><span style="float:right;font-size:13px;color:#7c3aed;">30 mins</span></td></tr>
                  <tr><td style="padding:14px;"><strong style="font-size:13px;color:#5b21b6;">Need to reschedule?</strong><span style="float:right;font-size:13px;color:#7c3aed;">Reply to this email</span></td></tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px auto 0;"><tr><td style="background:#6d28d9;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 22px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">View Appointment</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "q3_sales_report": {
        "label": "Q3 Sales Report",
        "subject": "Q3 performance snapshot",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#ecfeff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#ecfeff;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="650" cellpadding="0" cellspacing="0" style="width:100%;max-width:650px;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid #99f6e4;box-shadow:0 20px 36px rgba(13,148,136,.14);">
              <tr><td style="padding:22px 24px;background:#0f766e;color:#ffffff;">
                <h2 style="margin:0;font-size:30px;line-height:1.15;">Q3 Sales Report</h2>
                <p style="margin:8px 0 0;font-size:13px;color:#ccfbf1;">Executive performance dashboard</p>
              </td></tr>
              <tr><td style="padding:18px 24px 24px;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                  <tr>
                    <td width="33.33%" style="padding:0 8px 10px 0;"><div style="padding:13px;border:1px solid #99f6e4;border-radius:12px;background:#f0fdfa;"><p style="margin:0;font-size:11px;color:#0f766e;letter-spacing:.06em;text-transform:uppercase;">Revenue</p><p style="margin:6px 0 0;font-size:24px;font-weight:700;color:#134e4a;">$2.4M</p></div></td>
                    <td width="33.33%" style="padding:0 4px 10px;"><div style="padding:13px;border:1px solid #99f6e4;border-radius:12px;background:#f0fdfa;"><p style="margin:0;font-size:11px;color:#0f766e;letter-spacing:.06em;text-transform:uppercase;">Conversion</p><p style="margin:6px 0 0;font-size:24px;font-weight:700;color:#134e4a;">8.7%</p></div></td>
                    <td width="33.33%" style="padding:0 0 10px 8px;"><div style="padding:13px;border:1px solid #99f6e4;border-radius:12px;background:#f0fdfa;"><p style="margin:0;font-size:11px;color:#0f766e;letter-spacing:.06em;text-transform:uppercase;">Pipeline</p><p style="margin:6px 0 0;font-size:24px;font-weight:700;color:#134e4a;">$6.1M</p></div></td>
                  </tr>
                </table>
                <div style="margin-top:8px;border:1px solid #99f6e4;border-radius:12px;padding:14px;background:#f8fffe;">
                  <p style="margin:0 0 10px;font-size:12px;color:#0f766e;letter-spacing:.06em;text-transform:uppercase;">Quarter trend</p>
                  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
                    <td width="20%" style="height:68px;vertical-align:bottom;"><div style="height:28px;border-radius:7px 7px 0 0;background:#99f6e4;"></div></td>
                    <td width="20%" style="height:68px;vertical-align:bottom;padding-left:6px;"><div style="height:39px;border-radius:7px 7px 0 0;background:#5eead4;"></div></td>
                    <td width="20%" style="height:68px;vertical-align:bottom;padding-left:6px;"><div style="height:50px;border-radius:7px 7px 0 0;background:#2dd4bf;"></div></td>
                    <td width="20%" style="height:68px;vertical-align:bottom;padding-left:6px;"><div style="height:44px;border-radius:7px 7px 0 0;background:#14b8a6;"></div></td>
                    <td width="20%" style="height:68px;vertical-align:bottom;padding-left:6px;"><div style="height:62px;border-radius:7px 7px 0 0;background:#0d9488;"></div></td>
                  </tr></table>
                </div>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "canva_quarterly_board_report": {
        "label": "Canva Quarterly Board Report",
        "subject": "Wins, highlights, and quarterly performance update",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f0f1f5;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f0f1f5;padding:24px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #d9dbe5;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:22px 24px;background:linear-gradient(135deg,#141b4d 0%,#2452e8 100%);color:#ffffff;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#dbeafe;">Board Update</p>
                <h2 style="margin:8px 0 0;font-size:30px;line-height:1.15;">Quarterly Performance Summary</h2>
                <p style="margin:9px 0 0;font-size:14px;line-height:1.6;color:#e0e7ff;">A concise snapshot of wins, KPI movement, and next-quarter priorities.</p>
              </td></tr>
              <tr><td style="padding:20px 24px;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                  <tr>
                    <td width="33.33%" style="padding:0 6px 8px 0;">
                      <div style="padding:12px;border:1px solid #dbeafe;border-radius:12px;background:#f8faff;text-align:center;">
                        <p style="margin:0;font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:#1d4ed8;">Revenue</p>
                        <p style="margin:6px 0 0;font-size:24px;font-weight:700;color:#1e3a8a;">+15%</p>
                      </div>
                    </td>
                    <td width="33.33%" style="padding:0 3px 8px;">
                      <div style="padding:12px;border:1px solid #dbeafe;border-radius:12px;background:#f8faff;text-align:center;">
                        <p style="margin:0;font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:#1d4ed8;">New Clients</p>
                        <p style="margin:6px 0 0;font-size:24px;font-weight:700;color:#1e3a8a;">+5</p>
                      </div>
                    </td>
                    <td width="33.33%" style="padding:0 0 8px 6px;">
                      <div style="padding:12px;border:1px solid #dbeafe;border-radius:12px;background:#f8faff;text-align:center;">
                        <p style="margin:0;font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:#1d4ed8;">Retention</p>
                        <p style="margin:6px 0 0;font-size:24px;font-weight:700;color:#1e3a8a;">92%</p>
                      </div>
                    </td>
                  </tr>
                </table>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:8px;">
                  <tr>
                    <td style="padding:14px;border:1px solid #dbeafe;border-radius:12px;background:#f6f8ff;">
                      <h3 style="margin:0 0 8px;font-size:16px;color:#1e3a8a;">Highlights</h3>
                      <p style="margin:0;font-size:13px;line-height:1.7;color:#334155;">Closed 3 enterprise renewals, improved outbound conversion, and reduced average sales cycle by 9 days.</p>
                    </td>
                  </tr>
                  <tr><td style="height:8px;font-size:0;line-height:0;">&nbsp;</td></tr>
                  <tr>
                    <td style="padding:14px;border:1px solid #dbeafe;border-radius:12px;background:#f6f8ff;">
                      <h3 style="margin:0 0 8px;font-size:16px;color:#1e3a8a;">Next Quarter Focus</h3>
                      <p style="margin:0;font-size:13px;line-height:1.7;color:#334155;">Expand enterprise pipeline, launch partner-led campaigns, and increase upsell rate across top segments.</p>
                    </td>
                  </tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#2452e8;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 20px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">View Full Deck</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "brand_story": {
        "label": "Brand Story Email",
        "subject": "The story behind Falayn",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#fffaf0;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fffaf0;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border-radius:18px;overflow:hidden;border:1px solid #fed7aa;box-shadow:0 20px 38px rgba(234,88,12,.12);">
              <tr><td style="padding:26px;background:linear-gradient(135deg,#7c2d12 0%,#ea580c 100%);color:#ffffff;">
                <p style="margin:0;font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:#ffedd5;">Brand Story</p>
                <h2 style="margin:10px 0 0;font-size:34px;line-height:1.12;">Why we built Falayn</h2>
              </td></tr>
              <tr><td style="padding:24px 26px;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
                  <td width="58%" style="vertical-align:top;padding-right:10px;">
                    <p style="margin:0;font-size:15px;line-height:1.8;color:#7c2d12;">Falayn was born from one frustration: great teams losing momentum because communication tools felt slow and fragmented.</p>
                    <blockquote style="margin:14px 0 0;padding:0 0 0 12px;border-left:3px solid #f97316;font-size:17px;line-height:1.6;color:#9a3412;">"Every email should look premium and still be effortless to create."</blockquote>
                  </td>
                  <td width="42%" style="vertical-align:top;padding-left:10px;">
                    <div style="height:178px;border-radius:12px;background:linear-gradient(145deg,#fdba74 0%,#fb923c 100%);"></div>
                  </td>
                </tr></table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin-top:16px;"><tr><td style="background:#ea580c;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 20px;color:#ffffff;text-decoration:none;font-size:14px;font-weight:700;">Read Full Story</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "co_lab_invite": {
        "label": "Co-Lab Invite",
        "subject": "Invitation: join our Co-Lab event",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#fdf4ff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fdf4ff;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="580" cellpadding="0" cellspacing="0" style="width:100%;max-width:580px;background:#ffffff;border-radius:20px;overflow:hidden;border:1px solid #e9d5ff;box-shadow:0 22px 40px rgba(162,28,175,.15);">
              <tr><td style="padding:26px;background:linear-gradient(135deg,#701a75 0%,#c026d3 100%);color:#ffffff;text-align:center;">
                <p style="margin:0;font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:#f5d0fe;">Community Event</p>
                <h2 style="margin:10px 0 0;font-size:32px;line-height:1.15;">Co-Lab Invite</h2>
              </td></tr>
              <tr><td style="padding:22px;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#faf5ff;border:1px solid #e9d5ff;border-radius:14px;overflow:hidden;">
                  <tr><td style="padding:14px 16px;border-bottom:1px solid #e9d5ff;"><span style="font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:#7e22ce;">Date</span><strong style="float:right;font-size:15px;color:#581c87;">[Date]</strong></td></tr>
                  <tr><td style="padding:14px 16px;border-bottom:1px solid #e9d5ff;"><span style="font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:#7e22ce;">Time</span><strong style="float:right;font-size:15px;color:#581c87;">[Time]</strong></td></tr>
                  <tr><td style="padding:14px 16px;"><span style="font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:#7e22ce;">Format</span><strong style="float:right;font-size:15px;color:#581c87;">Live + Q&amp;A</strong></td></tr>
                </table>
                <p style="margin:14px 0 0;font-size:13px;line-height:1.75;color:#7e22ce;">Join us for real campaign breakdowns, tactical demos, and peer networking.</p>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:14px auto 0;"><tr><td style="background:#a21caf;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 22px;color:#ffffff;font-size:14px;font-weight:700;text-decoration:none;">Reserve Seat</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "marketing_blast": {
        "label": "Marketing Blast",
        "subject": "Launch offer inside - limited time",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#fff1f2;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fff1f2;padding:24px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border-radius:20px;overflow:hidden;box-shadow:0 24px 44px rgba(225,29,72,.18);">
              <tr><td style="padding:32px 26px;background:linear-gradient(135deg,#9f1239 0%,#f43f5e 100%);color:#ffffff;text-align:center;">
                <p style="margin:0;font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:#ffe4e6;">Top Pick Campaign</p>
                <h1 style="margin:10px 0 0;font-size:40px;line-height:1.02;">Big Launch Week</h1>
                <p style="margin:9px 0 0;font-size:15px;line-height:1.6;color:#ffe4e6;">A bold promo layout made for high click-through.</p>
              </td></tr>
              <tr><td style="padding:26px 26px 26px;">
                <div style="border:2px dashed #fda4af;border-radius:16px;padding:14px;text-align:center;background:#fff7f8;">
                  <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#be123c;">Limited code</p>
                  <p style="margin:7px 0 0;font-size:36px;font-weight:700;color:#9f1239;">LAUNCH25</p>
                </div>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:14px;"><tr>
                  <td width="50%" style="padding:0 6px 0 0;"><div style="background:#fff1f2;border:1px solid #fecdd3;border-radius:12px;padding:12px;"><p style="margin:0;font-size:12px;color:#be123c;">Offer window</p><p style="margin:6px 0 0;font-size:18px;font-weight:700;color:#9f1239;">72 hours</p></div></td>
                  <td width="50%" style="padding:0 0 0 6px;"><div style="background:#fff1f2;border:1px solid #fecdd3;border-radius:12px;padding:12px;"><p style="margin:0;font-size:12px;color:#be123c;">Savings</p><p style="margin:6px 0 0;font-size:18px;font-weight:700;color:#9f1239;">Up to 25%</p></div></td>
                </tr></table>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:16px;">
                  <tr>
                    <td style="padding:14px;border:1px solid #fecdd3;border-radius:12px;background:#fff8fa;">
                      <p style="margin:0 0 8px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#be123c;">What you unlock</p>
                      <p style="margin:0;font-size:14px;line-height:1.7;color:#881337;">Premium templates, smarter audience targeting, and launch analytics to improve campaign results faster.</p>
                    </td>
                  </tr>
                </table>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:12px;">
                  <tr>
                    <td width="33.33%" style="padding:0 6px 0 0;"><div style="border:1px solid #fecdd3;border-radius:12px;background:#fff1f2;padding:11px;text-align:center;"><p style="margin:0;font-size:11px;color:#be123c;text-transform:uppercase;letter-spacing:.06em;">Templates</p><p style="margin:5px 0 0;font-size:20px;font-weight:700;color:#9f1239;">120+</p></div></td>
                    <td width="33.33%" style="padding:0 3px;"><div style="border:1px solid #fecdd3;border-radius:12px;background:#fff1f2;padding:11px;text-align:center;"><p style="margin:0;font-size:11px;color:#be123c;text-transform:uppercase;letter-spacing:.06em;">Avg CTR Lift</p><p style="margin:5px 0 0;font-size:20px;font-weight:700;color:#9f1239;">+18%</p></div></td>
                    <td width="33.33%" style="padding:0 0 0 6px;"><div style="border:1px solid #fecdd3;border-radius:12px;background:#fff1f2;padding:11px;text-align:center;"><p style="margin:0;font-size:11px;color:#be123c;text-transform:uppercase;letter-spacing:.06em;">Support</p><p style="margin:5px 0 0;font-size:20px;font-weight:700;color:#9f1239;">24/7</p></div></td>
                  </tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:18px auto 0;"><tr><td style="background:#e11d48;border-radius:999px;"><a href="#" style="display:inline-block;padding:12px 24px;color:#ffffff;font-size:14px;font-weight:700;text-decoration:none;">Claim Offer</a></td></tr></table>
                <p style="margin:10px 0 0;font-size:12px;line-height:1.6;color:#be123c;text-align:center;">Offer ends in 72 hours.</p>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "savvy_finance": {
        "label": "Savvy Finance",
        "subject": "Your weekly market digest",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#0b1020;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#0b1020;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#111827;border:1px solid #1f2937;border-radius:16px;overflow:hidden;box-shadow:0 24px 46px rgba(5,46,22,.4);">
              <tr><td style="padding:20px 24px;border-bottom:1px solid #1f2937;">
                <table role="presentation" width="100%"><tr><td><strong style="font-size:22px;color:#86efac;">Savvy Finance</strong></td><td align="right" style="font-size:12px;color:#34d399;">Weekly Brief</td></tr></table>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#34d399;">Market pulse</p>
                <h2 style="margin:9px 0 0;font-size:30px;line-height:1.1;color:#ecfdf5;">Portfolio snapshot</h2>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:14px;">
                  <tr><td style="padding:12px;border:1px solid #14532d;background:#052e16;color:#bbf7d0;font-size:13px;border-radius:10px;">NASDAQ <strong style="float:right;color:#86efac;">+1.9%</strong></td></tr>
                  <tr><td style="height:8px;font-size:0;line-height:0;">&nbsp;</td></tr>
                  <tr><td style="padding:12px;border:1px solid #14532d;background:#052e16;color:#bbf7d0;font-size:13px;border-radius:10px;">S&amp;P 500 <strong style="float:right;color:#86efac;">+1.2%</strong></td></tr>
                  <tr><td style="height:8px;font-size:0;line-height:0;">&nbsp;</td></tr>
                  <tr><td style="padding:12px;border:1px solid #14532d;background:#052e16;color:#bbf7d0;font-size:13px;border-radius:10px;">BTC <strong style="float:right;color:#86efac;">+3.4%</strong></td></tr>
                </table>
                <div style="margin-top:14px;padding:12px;border-radius:10px;background:#0f172a;border:1px solid #1f2937;font-size:12px;line-height:1.7;color:#86efac;">This digest is for informational use and not financial advice.</div>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin-top:14px;"><tr><td style="background:#16a34a;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 20px;color:#ffffff;font-size:14px;font-weight:700;text-decoration:none;">Open Insights</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "falayn_jobseeker_welcome": {
        "label": "Falayn Jobseeker Welcome",
        "subject": "Welcome to FALAYN - your job journey starts now",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#eef4ff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eef4ff;padding:24px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #dbeafe;border-radius:18px;overflow:hidden;">
              <tr><td style="padding:28px 26px;background:linear-gradient(135deg,#0b1220 0%,#1d4ed8 100%);color:#ffffff;">
                <p style="margin:0;font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:#bfdbfe;">Jobseeker Onboarding</p>
                <h1 style="margin:10px 0 0;font-size:30px;line-height:1.15;">Welcome, [First Name]</h1>
                <p style="margin:10px 0 0;font-size:15px;line-height:1.7;color:#dbeafe;">Your FALAYN profile is live. Discover roles, apply faster, and track every application in one place.</p>
              </td></tr>
              <tr><td style="padding:22px 26px;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                  <tr>
                    <td width="33.33%" style="padding:0 6px 0 0;vertical-align:top;"><div style="border:1px solid #dbeafe;border-radius:12px;background:#f8fbff;padding:12px;"><p style="margin:0;font-size:12px;font-weight:700;color:#1e3a8a;">Complete Profile</p><p style="margin:6px 0 0;font-size:12px;line-height:1.6;color:#475569;">Add skills, location, and experience.</p></div></td>
                    <td width="33.33%" style="padding:0 3px;vertical-align:top;"><div style="border:1px solid #dbeafe;border-radius:12px;background:#f8fbff;padding:12px;"><p style="margin:0;font-size:12px;font-weight:700;color:#1e3a8a;">Set Alerts</p><p style="margin:6px 0 0;font-size:12px;line-height:1.6;color:#475569;">Get matched roles instantly.</p></div></td>
                    <td width="33.33%" style="padding:0 0 0 6px;vertical-align:top;"><div style="border:1px solid #dbeafe;border-radius:12px;background:#f8fbff;padding:12px;"><p style="margin:0;font-size:12px;font-weight:700;color:#1e3a8a;">Apply Smart</p><p style="margin:6px 0 0;font-size:12px;line-height:1.6;color:#475569;">Use one-click apply and tracking.</p></div></td>
                  </tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#1d4ed8;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 20px;color:#ffffff;font-size:14px;font-weight:700;text-decoration:none;">Start Applying</a></td></tr></table>
              </td></tr>
              <tr><td align="center" style="padding:16px 24px;border-top:1px solid #e5e7eb;background:#fcfdff;">
                <img src="https://www.falayn.com/static/images/falayn-logo.png" alt="Falayn logo" style="display:block;margin:0 auto 8px;max-width:42px;height:auto;border:0;outline:none;" />
                <div style="font-size:18px;font-weight:800;letter-spacing:.14em;color:#1f2937;">FALAYN</div>
                <div style="margin-top:4px;font-size:12px;color:#64748b;"><a href="https://www.falayn.com" style="color:#64748b;text-decoration:none;">www.falayn.com</a></div>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "falayn_recruiter_welcome": {
        "label": "Falayn Recruiter Welcome",
        "subject": "Welcome to FALAYN Recruiter Hub",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f3faf7;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3faf7;padding:24px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #ccefe0;border-radius:18px;overflow:hidden;">
              <tr><td style="padding:28px 26px;background:linear-gradient(135deg,#064e3b 0%,#0f766e 100%);color:#ffffff;">
                <p style="margin:0;font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:#a7f3d0;">Recruiter Onboarding</p>
                <h1 style="margin:10px 0 0;font-size:30px;line-height:1.15;">Welcome to FALAYN, [First Name]</h1>
                <p style="margin:10px 0 0;font-size:15px;line-height:1.7;color:#d1fae5;">Your hiring workspace is ready. Post jobs, review applicants, and engage top candidates faster.</p>
              </td></tr>
              <tr><td style="padding:22px 26px;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                  <tr><td style="padding:10px 12px;border:1px solid #ccefe0;border-radius:10px;background:#f0fdf8;font-size:13px;color:#134e4a;line-height:1.65;">
                    <strong style="color:#065f46;">Quick setup checklist:</strong> publish first job, assign your team, and enable automated follow-ups.
                  </td></tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#0f766e;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 20px;color:#ffffff;font-size:14px;font-weight:700;text-decoration:none;">Post a Job</a></td></tr></table>
              </td></tr>
              <tr><td align="center" style="padding:16px 24px;border-top:1px solid #e5e7eb;background:#fcfffd;">
                <img src="https://www.falayn.com/static/images/falayn-logo.png" alt="Falayn logo" style="display:block;margin:0 auto 8px;max-width:42px;height:auto;border:0;outline:none;" />
                <div style="font-size:18px;font-weight:800;letter-spacing:.14em;color:#1f2937;">FALAYN</div>
                <div style="margin-top:4px;font-size:12px;color:#64748b;"><a href="https://www.falayn.com" style="color:#64748b;text-decoration:none;">www.falayn.com</a></div>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "falayn_job_application_followup": {
        "label": "Job Application Follow-Up",
        "subject": "Update on your application - [Job Title]",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#fff7ed;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fff7ed;padding:24px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="610" cellpadding="0" cellspacing="0" style="width:100%;max-width:610px;background:#ffffff;border:1px solid #fed7aa;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:24px 24px;background:linear-gradient(135deg,#9a3412 0%,#ea580c 100%);color:#fff;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#ffedd5;">Application Follow-Up</p>
                <h2 style="margin:8px 0 0;font-size:28px;line-height:1.15;">Hi [First Name], thanks for applying</h2>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 10px;font-size:14px;line-height:1.75;color:#7c2d12;">We reviewed your application for <strong>[Job Title]</strong> at <strong>[Company]</strong>. We are currently shortlisting candidates and will share the next step by <strong>[Date]</strong>.</p>
                <p style="margin:0;font-size:14px;line-height:1.75;color:#7c2d12;">If you have updated resume links or portfolio highlights, reply directly to this email and we will attach them to your profile.</p>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#ea580c;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 20px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">View Application Status</a></td></tr></table>
              </td></tr>
              <tr><td align="center" style="padding:16px 24px;border-top:1px solid #f3f4f6;background:#fffdfa;">
                <img src="https://www.falayn.com/static/images/falayn-logo.png" alt="Falayn logo" style="display:block;margin:0 auto 8px;max-width:42px;height:auto;border:0;outline:none;" />
                <div style="font-size:18px;font-weight:800;letter-spacing:.14em;color:#1f2937;">FALAYN</div>
                <div style="margin-top:4px;font-size:12px;color:#64748b;"><a href="https://www.falayn.com" style="color:#64748b;text-decoration:none;">www.falayn.com</a></div>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "falayn_recruiter_shortlist_update": {
        "label": "Recruiter Shortlist Update",
        "subject": "Top candidates shortlist for [Role Name]",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#eef2ff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eef2ff;padding:24px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #c7d2fe;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:24px 24px;background:linear-gradient(135deg,#312e81 0%,#4f46e5 100%);color:#fff;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#c7d2fe;">Hiring Pipeline</p>
                <h2 style="margin:8px 0 0;font-size:28px;line-height:1.15;">Shortlist ready for [Role Name]</h2>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 12px;font-size:14px;line-height:1.75;color:#312e81;">Hi [First Name], we have shortlisted strong candidates for your role. Here is the current snapshot:</p>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                  <tr>
                    <td width="33.33%" style="padding:0 6px 0 0;"><div style="border:1px solid #c7d2fe;border-radius:10px;background:#f5f7ff;padding:10px;text-align:center;"><p style="margin:0;font-size:11px;color:#4f46e5;text-transform:uppercase;letter-spacing:.06em;">Reviewed</p><p style="margin:6px 0 0;font-size:20px;font-weight:700;color:#312e81;">[120]</p></div></td>
                    <td width="33.33%" style="padding:0 3px;"><div style="border:1px solid #c7d2fe;border-radius:10px;background:#f5f7ff;padding:10px;text-align:center;"><p style="margin:0;font-size:11px;color:#4f46e5;text-transform:uppercase;letter-spacing:.06em;">Shortlisted</p><p style="margin:6px 0 0;font-size:20px;font-weight:700;color:#312e81;">[18]</p></div></td>
                    <td width="33.33%" style="padding:0 0 0 6px;"><div style="border:1px solid #c7d2fe;border-radius:10px;background:#f5f7ff;padding:10px;text-align:center;"><p style="margin:0;font-size:11px;color:#4f46e5;text-transform:uppercase;letter-spacing:.06em;">Interview Ready</p><p style="margin:6px 0 0;font-size:20px;font-weight:700;color:#312e81;">[8]</p></div></td>
                  </tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#4f46e5;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 20px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">Open Shortlist</a></td></tr></table>
              </td></tr>
              <tr><td align="center" style="padding:16px 24px;border-top:1px solid #e5e7eb;background:#fbfbff;">
                <img src="https://www.falayn.com/static/images/falayn-logo.png" alt="Falayn logo" style="display:block;margin:0 auto 8px;max-width:42px;height:auto;border:0;outline:none;" />
                <div style="font-size:18px;font-weight:800;letter-spacing:.14em;color:#1f2937;">FALAYN</div>
                <div style="margin-top:4px;font-size:12px;color:#64748b;"><a href="https://www.falayn.com" style="color:#64748b;text-decoration:none;">www.falayn.com</a></div>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "falayn_job_application_thank_you": {
        "label": "Job Application Thank You",
        "subject": "Thank you for applying on FALAYN",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f0f9ff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f0f9ff;padding:24px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="610" cellpadding="0" cellspacing="0" style="width:100%;max-width:610px;background:#ffffff;border:1px solid #bae6fd;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:24px;background:linear-gradient(135deg,#0c4a6e 0%,#0284c7 100%);color:#fff;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#e0f2fe;">Application Received</p>
                <h2 style="margin:8px 0 0;font-size:28px;line-height:1.15;">Thank you for applying, [First Name]</h2>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 10px;font-size:14px;line-height:1.75;color:#0c4a6e;">We received your application for <strong>[Job Title]</strong> at <strong>[Company]</strong>.</p>
                <p style="margin:0;font-size:14px;line-height:1.75;color:#0c4a6e;">Our hiring team is reviewing submissions and you will hear from us soon with the next step.</p>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#0284c7;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 20px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">Track Application</a></td></tr></table>
              </td></tr>
              <tr><td align="center" style="padding:16px 24px;border-top:1px solid #e5e7eb;background:#fafdff;">
                <img src="https://www.falayn.com/static/images/falayn-logo.png" alt="Falayn logo" style="display:block;margin:0 auto 8px;max-width:42px;height:auto;border:0;outline:none;" />
                <div style="font-size:18px;font-weight:800;letter-spacing:.14em;color:#1f2937;">FALAYN</div>
                <div style="margin-top:4px;font-size:12px;color:#64748b;"><a href="https://www.falayn.com" style="color:#64748b;text-decoration:none;">www.falayn.com</a></div>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "falayn_jobseeker_interview_invite": {
        "label": "Jobseeker Interview Invite",
        "subject": "Interview invite for [Job Title] - FALAYN",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f5f3ff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f5f3ff;padding:24px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="610" cellpadding="0" cellspacing="0" style="width:100%;max-width:610px;background:#ffffff;border:1px solid #ddd6fe;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:24px;background:linear-gradient(135deg,#4c1d95 0%,#7c3aed 100%);color:#fff;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#ede9fe;">Interview Stage</p>
                <h2 style="margin:8px 0 0;font-size:28px;line-height:1.15;">You are shortlisted for interview</h2>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 10px;font-size:14px;line-height:1.75;color:#4c1d95;">Hi [First Name], congratulations. You are invited for an interview for <strong>[Job Title]</strong>.</p>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#faf5ff;border:1px solid #e9d5ff;border-radius:12px;">
                  <tr><td style="padding:12px;border-bottom:1px solid #e9d5ff;font-size:13px;color:#6d28d9;">Date: <strong>[Date]</strong></td></tr>
                  <tr><td style="padding:12px;border-bottom:1px solid #e9d5ff;font-size:13px;color:#6d28d9;">Time: <strong>[Time]</strong></td></tr>
                  <tr><td style="padding:12px;font-size:13px;color:#6d28d9;">Mode: <strong>[Virtual / In-Person]</strong></td></tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#7c3aed;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 20px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">Confirm Interview</a></td></tr></table>
              </td></tr>
              <tr><td align="center" style="padding:16px 24px;border-top:1px solid #e5e7eb;background:#fcfbff;">
                <img src="https://www.falayn.com/static/images/falayn-logo.png" alt="Falayn logo" style="display:block;margin:0 auto 8px;max-width:42px;height:auto;border:0;outline:none;" />
                <div style="font-size:18px;font-weight:800;letter-spacing:.14em;color:#1f2937;">FALAYN</div>
                <div style="margin-top:4px;font-size:12px;color:#64748b;"><a href="https://www.falayn.com" style="color:#64748b;text-decoration:none;">www.falayn.com</a></div>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "falayn_recruiter_application_received": {
        "label": "Recruiter Application Received",
        "subject": "New application received for [Role Name]",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#ecfdf5;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#ecfdf5;padding:24px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #a7f3d0;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:24px;background:linear-gradient(135deg,#14532d 0%,#16a34a 100%);color:#fff;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#dcfce7;">Recruiter Alert</p>
                <h2 style="margin:8px 0 0;font-size:28px;line-height:1.15;">A new candidate has applied</h2>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 10px;font-size:14px;line-height:1.75;color:#14532d;">A fresh application has been submitted for <strong>[Role Name]</strong>.</p>
                <p style="margin:0;font-size:14px;line-height:1.75;color:#14532d;">Review profile highlights, scorecard, and resume in your recruiter dashboard.</p>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#16a34a;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 20px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">Review Candidate</a></td></tr></table>
              </td></tr>
              <tr><td align="center" style="padding:16px 24px;border-top:1px solid #e5e7eb;background:#fbfffd;">
                <img src="https://www.falayn.com/static/images/falayn-logo.png" alt="Falayn logo" style="display:block;margin:0 auto 8px;max-width:42px;height:auto;border:0;outline:none;" />
                <div style="font-size:18px;font-weight:800;letter-spacing:.14em;color:#1f2937;">FALAYN</div>
                <div style="margin-top:4px;font-size:12px;color:#64748b;"><a href="https://www.falayn.com" style="color:#64748b;text-decoration:none;">www.falayn.com</a></div>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "falayn_recruiter_feedback_request": {
        "label": "Recruiter Feedback Request",
        "subject": "Please share interview feedback for [Candidate Name]",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#eff6ff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eff6ff;padding:24px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #bfdbfe;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:24px;background:linear-gradient(135deg,#1e3a8a 0%,#2563eb 100%);color:#fff;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#dbeafe;">Hiring Team</p>
                <h2 style="margin:8px 0 0;font-size:28px;line-height:1.15;">Interview feedback pending</h2>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 10px;font-size:14px;line-height:1.75;color:#1e3a8a;">Please submit your feedback for <strong>[Candidate Name]</strong> (role: <strong>[Role Name]</strong>) so we can move the pipeline forward.</p>
                <p style="margin:0;font-size:14px;line-height:1.75;color:#1e3a8a;">Your notes help us speed up decisions and improve candidate experience.</p>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#2563eb;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 20px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">Submit Feedback</a></td></tr></table>
              </td></tr>
              <tr><td align="center" style="padding:16px 24px;border-top:1px solid #e5e7eb;background:#fbfdff;">
                <img src="https://www.falayn.com/static/images/falayn-logo.png" alt="Falayn logo" style="display:block;margin:0 auto 8px;max-width:42px;height:auto;border:0;outline:none;" />
                <div style="font-size:18px;font-weight:800;letter-spacing:.14em;color:#1f2937;">FALAYN</div>
                <div style="margin-top:4px;font-size:12px;color:#64748b;"><a href="https://www.falayn.com" style="color:#64748b;text-decoration:none;">www.falayn.com</a></div>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "canva_finbank_account_ready": {
        "label": "FinBank Account Ready",
        "subject": "Your account is ready",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f0f1f5;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f0f1f5;padding:0;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center" style="padding:0;">
            <table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:100%;max-width:600px;background:#ffffff;min-height:600px;">
              <tr><td style="padding:24px 24px 16px;text-align:center;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                  <tr>
                    <td width="34%">&nbsp;</td>
                    <td width="10%" align="center"><img src="https://3upktlgb5buncogehskubgtr2pctpkjghepuswzmwho.canva-cdn.email/2fcc6b7420cbeb0685a89c7a68c635f1.png" alt="" width="28" style="display:block;width:28px;height:auto;" /></td>
                    <td width="56%" align="left" style="color:#0e1b10;font-size:29px;font-weight:700;letter-spacing:-0.04em;line-height:1;">FinBank</td>
                  </tr>
                </table>
              </td></tr>
              <tr><td style="padding:0 24px 16px;">
                <img src="https://3upktlgb5buncogehskubgtr2pctpkjghepuswzmwho.canva-cdn.email/830b751dd95f33ca2cef37c333f31a1b.png" alt="" width="552" style="display:block;width:100%;max-width:552px;height:auto;" />
              </td></tr>
              <tr><td style="padding:0 24px 10px;text-align:center;color:#0e1b10;font-size:19px;line-height:1.2;">
                <strong style="letter-spacing:-0.04em;">Instant payments</strong> anytime, anywhere.<br />
              </td></tr>
              <tr><td style="padding:0 24px 10px;text-align:center;color:#0e1b10;font-size:19px;line-height:1.2;">
                <strong style="letter-spacing:-0.04em;">Smart budgeting</strong> with real-time insights.<br />
              </td></tr>
              <tr><td style="padding:0 24px 16px;text-align:center;color:#0e1b10;font-size:19px;line-height:1.2;">
                <strong style="letter-spacing:-0.04em;">Bank-level security</strong> built in.<br />
              </td></tr>
              <tr><td style="padding:0 24px 16px;">
                <div style="height:1px;background:#bfc3c8;border-radius:999px;"></div>
              </td></tr>
              <tr><td style="padding:0 24px 16px;text-align:center;color:#0e1b10;font-size:29px;font-weight:700;letter-spacing:-0.04em;line-height:1;">
                Your account is ready<br />
              </td></tr>
              <tr><td style="padding:0 24px 16px;text-align:center;color:#0e1b10;font-size:15px;line-height:1.4;">
                Enjoy instant access, smarter insights, and the confidence of bank-level security anytime, anywhere.
              </td></tr>
              <tr><td style="padding:8px 24px 24px;text-align:center;">
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:0 auto;">
                  <tr><td style="background:#00c4cc;border-radius:100px;">
                    <a href="#" style="display:inline-block;padding:14px 34px;color:#ffffff;font-size:19px;font-weight:700;text-decoration:none;">Login</a>
                  </td></tr>
                </table>
              </td></tr>
              <tr><td style="padding:31px 24px;background:#070300;color:#f6f5f1;">
                <h2 style="margin:0 0 16px;font-size:24px;line-height:1.2;">Need help?</h2>
                <p style="margin:0 0 16px;font-size:17px;line-height:1.2;">
                  Call us at <a href="tel:18001234567" style="color:#f6f5f1;text-decoration:none;font-weight:700;">1-800-123-4567</a>,
                  start a <strong>live chat</strong> in the app, or visit our <strong>Help Center</strong> anytime.
                </p>
                <p style="margin:0;color:#bfc3c8;font-size:13px;line-height:1.15;">
                  No longer want these emails? <a href="{{ unsubscribe }}" style="color:inherit;">Unsubscribe</a>,
                  <a href="{{ update_preferences }}" style="color:inherit;">update preferences</a>, or
                  <a href="{{ view_in_browser }}" style="color:inherit;">view in browser</a>.<br />
                  123 Anywhere St., Any City, ST 12345
                </p>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "canva_streamline_save_30": {
        "label": "Streamline Save 30%",
        "subject": "Come back and save 30%",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f0f1f5;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f0f1f5;padding:0;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center" style="padding:0;">
            <table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:100%;max-width:600px;background:#ffffff;min-height:600px;">
              <tr><td style="padding:24px;background:#000000;color:#ffffff;text-align:center;letter-spacing:-0.02em;line-height:1.14;">
                Streamline<strong>Systems</strong>
              </td></tr>
              <tr><td style="padding:24px;">
                <h1 style="margin:0;text-align:center;font-family:Georgia,serif;font-size:32px;line-height:1.25;">We'll save you a seat.</h1>
              </td></tr>
              <tr><td style="padding:0 24px 16px;">
                <div style="height:2px;background:#bfc3c8;border-radius:999px;max-width:419px;margin:0 auto;"></div>
              </td></tr>
              <tr><td style="padding:0 24px 12px;text-align:center;color:#000;font-size:16px;line-height:1.45;">
                We're sorry to see you go, but we understand.
              </td></tr>
              <tr><td style="padding:0 24px 16px;text-align:center;color:#000;font-size:16px;line-height:1.45;">
                Your subscription with <strong>Streamline Systems</strong> has been canceled, but if you ever decide to return, we'll be ready to help you pick up where you left off.
              </td></tr>
              <tr><td style="padding:0 24px 16px;text-align:center;">
                <img src="https://3upktlgb5buncogehskubgtr2pctpkjghepuswzmwho.canva-cdn.email/2b0cf1ffdcf6369d4e0d5cdc8bfc2202.png" alt="" width="31" style="display:inline-block;width:31px;height:auto;" />
              </td></tr>
              <tr><td style="padding:0 24px 16px;background:#000000;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#000000;">
                  <tr>
                    <td width="46%" valign="middle" style="padding:0 6px 0 0;">
                      <img src="https://3upktlgb5buncogehskubgtr2pctpkjghepuswzmwho.canva-cdn.email/2d27bd4234ed64a8a2eba26b3e1bc7ea.jpg" alt="" width="254" style="display:block;width:100%;max-width:254px;height:auto;" />
                    </td>
                    <td width="54%" valign="top" style="padding:12px;color:#ffffff;">
                      <h2 style="margin:0 0 10px;font-family:Georgia,serif;font-size:32px;line-height:1.2;">Come back<br />&amp; save 30%</h2>
                      <p style="margin:0;font-size:13px;line-height:1.5;">If you rejoin within the next 14 days, you'll receive 30% off your first 3 months plus priority onboarding to get you up and running fast.</p>
                    </td>
                  </tr>
                </table>
              </td></tr>
              <tr><td style="padding:12px 24px 24px;text-align:center;">
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:0 auto;">
                  <tr><td style="background:#ffffff;border:2px solid #bfc3c8;border-radius:106px;">
                    <a href="#" style="display:inline-block;padding:10px 28px;color:#000000;font-size:16px;text-decoration:none;">Restart subscription</a>
                  </td></tr>
                </table>
              </td></tr>
              <tr><td style="padding:17px 24px;background:#efefef;color:#000000;text-align:center;font-size:13px;line-height:1.2;">
                <a href="{{ view_in_browser }}" style="color:inherit;">View email in browser</a><br />
                <a href="{{ update_preferences }}" style="color:inherit;">Update your preferences</a> or
                <a href="{{ unsubscribe }}" style="color:inherit;">unsubscribe</a>.<br /><br />
                <span style="color:#737373;">123 Anywhere St., Any City, ST 12345<br />Company Number: <a href="tel:12345678" style="color:#737373;text-decoration:none;">12345678</a><br />&copy; Company Inc.</span><br />
                <strong>Streamline Systems</strong>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "modern_product_launch_spotlight": {
        "label": "Modern Product Launch Spotlight",
        "subject": "Introducing Aurora 2.0 - built for faster teams",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f3f4f6;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #e5e7eb;border-radius:18px;overflow:hidden;">
              <tr><td style="padding:28px;background:linear-gradient(135deg,#111827 0%,#2563eb 100%);color:#ffffff;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#dbeafe;">New Release</p>
                <h1 style="margin:10px 0 0;font-size:34px;line-height:1.12;">Aurora 2.0 is live</h1>
                <p style="margin:10px 0 0;font-size:15px;line-height:1.7;color:#e5edff;max-width:500px;">A cleaner builder, faster workflows, and smarter campaign insights for high-performing teams.</p>
              </td></tr>
              <tr><td style="padding:22px 28px;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
                  <td width="33.33%" style="padding:0 8px 0 0;vertical-align:top;"><div style="border:1px solid #dbeafe;border-radius:12px;padding:14px;background:#f8fbff;"><strong style="font-size:13px;color:#1e40af;">Faster Editor</strong><p style="margin:8px 0 0;font-size:13px;line-height:1.6;color:#475569;">Build polished emails in minutes.</p></div></td>
                  <td width="33.33%" style="padding:0 4px;vertical-align:top;"><div style="border:1px solid #dbeafe;border-radius:12px;padding:14px;background:#f8fbff;"><strong style="font-size:13px;color:#1e40af;">Better Personalization</strong><p style="margin:8px 0 0;font-size:13px;line-height:1.6;color:#475569;">Higher relevance across segments.</p></div></td>
                  <td width="33.33%" style="padding:0 0 0 8px;vertical-align:top;"><div style="border:1px solid #dbeafe;border-radius:12px;padding:14px;background:#f8fbff;"><strong style="font-size:13px;color:#1e40af;">Live Metrics</strong><p style="margin:8px 0 0;font-size:13px;line-height:1.6;color:#475569;">Track impact in real time.</p></div></td>
                </tr></table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px auto 0;"><tr><td style="background:#2563eb;border-radius:999px;"><a href="#" style="display:inline-block;padding:12px 24px;color:#ffffff;font-size:14px;font-weight:700;text-decoration:none;">Explore Aurora 2.0</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "modern_weekly_digest_clean": {
        "label": "Modern Weekly Digest Clean",
        "subject": "Your weekly growth digest",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f8fafc;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f8fafc;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #e2e8f0;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:20px 24px;background:#0f172a;color:#ffffff;">
                <table role="presentation" width="100%"><tr><td><strong style="font-size:22px;">Weekly Digest</strong></td><td align="right" style="font-size:12px;color:#93c5fd;">Week {{week}}</td></tr></table>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <h2 style="margin:0;font-size:30px;line-height:1.12;color:#0f172a;">Top updates for your team</h2>
                <p style="margin:10px 0 16px;font-size:14px;line-height:1.7;color:#475569;">A concise summary of wins, experiments, and opportunities from this week.</p>
                <div style="padding:14px;border:1px solid #e2e8f0;border-radius:12px;background:#f8fafc;margin-bottom:10px;"><strong style="font-size:14px;color:#111827;">1) Open rate improved by 11%</strong><p style="margin:8px 0 0;font-size:13px;color:#4b5563;line-height:1.65;">Subject line variants and send-time optimization lifted engagement.</p></div>
                <div style="padding:14px;border:1px solid #e2e8f0;border-radius:12px;background:#f8fafc;margin-bottom:10px;"><strong style="font-size:14px;color:#111827;">2) New onboarding flow launched</strong><p style="margin:8px 0 0;font-size:13px;color:#4b5563;line-height:1.65;">Early indicators show faster activation in first 24 hours.</p></div>
                <div style="padding:14px;border:1px solid #e2e8f0;border-radius:12px;background:#f8fafc;"><strong style="font-size:14px;color:#111827;">3) Next week focus</strong><p style="margin:8px 0 0;font-size:13px;color:#4b5563;line-height:1.65;">Scale winning campaigns and tighten handoff workflows.</p></div>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "modern_webinar_invite_bold": {
        "label": "Modern Webinar Invite Bold",
        "subject": "You are invited: Growth Systems Live",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#faf5ff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#faf5ff;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:100%;max-width:600px;background:#ffffff;border:1px solid #e9d5ff;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:28px;background:linear-gradient(135deg,#581c87 0%,#9333ea 100%);color:#fff;text-align:center;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#f5d0fe;">Live Webinar</p>
                <h2 style="margin:10px 0 0;font-size:32px;line-height:1.15;">Growth Systems Live</h2>
                <p style="margin:10px 0 0;font-size:14px;line-height:1.7;color:#f3e8ff;">Thursday, 5:30 PM IST • 45 minutes • Q&A included</p>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 10px;font-size:14px;line-height:1.75;color:#4c1d95;">Join us for a practical session on building repeatable outbound systems that convert.</p>
                <ul style="margin:0 0 14px;padding-left:18px;color:#6b21a8;font-size:13px;line-height:1.8;">
                  <li>Template structures that improve reply rates</li>
                  <li>Segmentation frameworks that scale</li>
                  <li>Metrics that matter for weekly growth</li>
                </ul>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:6px auto 0;"><tr><td style="background:#9333ea;border-radius:999px;"><a href="#" style="display:inline-block;padding:12px 24px;color:#ffffff;font-size:14px;font-weight:700;text-decoration:none;">Reserve My Seat</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "modern_onboarding_day_zero": {
        "label": "Modern Onboarding Day Zero",
        "subject": "Welcome aboard - here is your fast start plan",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#eef2ff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eef2ff;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="610" cellpadding="0" cellspacing="0" style="width:100%;max-width:610px;background:#ffffff;border:1px solid #c7d2fe;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:24px;background:#1e1b4b;color:#fff;">
                <h2 style="margin:0;font-size:30px;line-height:1.15;">Welcome, [First Name]</h2>
                <p style="margin:8px 0 0;font-size:14px;line-height:1.7;color:#c7d2fe;">Let’s get you fully set up in under 10 minutes.</p>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid #e0e7ff;border-radius:12px;background:#f8faff;">
                  <tr><td style="padding:12px 14px;border-bottom:1px solid #e0e7ff;"><strong style="color:#3730a3;font-size:13px;">Step 1:</strong> <span style="font-size:13px;color:#4b5563;">Complete profile settings</span></td></tr>
                  <tr><td style="padding:12px 14px;border-bottom:1px solid #e0e7ff;"><strong style="color:#3730a3;font-size:13px;">Step 2:</strong> <span style="font-size:13px;color:#4b5563;">Import contacts or audience list</span></td></tr>
                  <tr><td style="padding:12px 14px;"><strong style="color:#3730a3;font-size:13px;">Step 3:</strong> <span style="font-size:13px;color:#4b5563;">Launch your first campaign</span></td></tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#4f46e5;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 22px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">Start Setup</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "modern_flash_sale_minimal": {
        "label": "Modern Flash Sale Minimal",
        "subject": "24-hour flash sale - ends tonight",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#fff7ed;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fff7ed;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:100%;max-width:600px;background:#ffffff;border:1px solid #fed7aa;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:24px;background:#7c2d12;color:#fff;text-align:center;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#fdba74;">Flash Sale</p>
                <h2 style="margin:10px 0 0;font-size:34px;line-height:1.1;">Save 35% today</h2>
              </td></tr>
              <tr><td style="padding:22px 24px;text-align:center;">
                <p style="margin:0;font-size:14px;line-height:1.75;color:#7c2d12;">Use code <strong>FLASH35</strong> before midnight to unlock limited-time pricing.</p>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px auto 0;"><tr><td style="background:#ea580c;border-radius:999px;"><a href="#" style="display:inline-block;padding:12px 24px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">Claim Offer</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "modern_feature_announcement_clean": {
        "label": "Modern Feature Announcement Clean",
        "subject": "New: Smart segmentation is now available",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f8fafc;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f8fafc;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #e2e8f0;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:24px;background:#0f172a;color:#fff;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#cbd5e1;">Feature Update</p>
                <h2 style="margin:10px 0 0;font-size:30px;line-height:1.15;">Smart segmentation is live</h2>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 10px;font-size:14px;line-height:1.75;color:#334155;">Build high-performing segments with intent, activity, and lifecycle conditions in one place.</p>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:12px;">
                  <tr><td style="padding:12px 14px;border-bottom:1px solid #e2e8f0;font-size:13px;color:#1e293b;">Behavior-based filters</td></tr>
                  <tr><td style="padding:12px 14px;border-bottom:1px solid #e2e8f0;font-size:13px;color:#1e293b;">Live preview audience counts</td></tr>
                  <tr><td style="padding:12px 14px;font-size:13px;color:#1e293b;">Reusable segment templates</td></tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#0ea5e9;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 22px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">Try Segmentation</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "modern_invoice_notice_pro": {
        "label": "Modern Invoice Notice Pro",
        "subject": "Invoice INV-2048 is ready",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f9fafb;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f9fafb;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #e5e7eb;border-radius:14px;overflow:hidden;">
              <tr><td style="padding:20px 24px;border-bottom:1px solid #e5e7eb;">
                <table role="presentation" width="100%"><tr><td><strong style="font-size:22px;color:#111827;">Invoice Ready</strong></td><td align="right" style="font-size:12px;color:#6b7280;">INV-2048</td></tr></table>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 12px;font-size:14px;line-height:1.75;color:#374151;">Hi [First Name], your latest invoice is now available for review.</p>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid #e5e7eb;border-radius:10px;">
                  <tr><td style="padding:10px 12px;border-bottom:1px solid #e5e7eb;font-size:13px;color:#4b5563;">Plan</td><td align="right" style="padding:10px 12px;border-bottom:1px solid #e5e7eb;font-size:13px;color:#111827;">Growth Annual</td></tr>
                  <tr><td style="padding:10px 12px;border-bottom:1px solid #e5e7eb;font-size:13px;color:#4b5563;">Amount</td><td align="right" style="padding:10px 12px;border-bottom:1px solid #e5e7eb;font-size:13px;color:#111827;">$1,290.00</td></tr>
                  <tr><td style="padding:10px 12px;font-size:13px;color:#4b5563;">Due date</td><td align="right" style="padding:10px 12px;font-size:13px;color:#111827;">{{due_date}}</td></tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#111827;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 22px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">View Invoice</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "modern_reengagement_soft_sell": {
        "label": "Modern Re-Engagement Soft Sell",
        "subject": "We saved your workspace - ready to come back?",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f5f3ff;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f5f3ff;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:100%;max-width:600px;background:#ffffff;border:1px solid #ddd6fe;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:24px;background:#312e81;color:#fff;">
                <h2 style="margin:0;font-size:30px;line-height:1.15;">Your workspace is waiting</h2>
                <p style="margin:8px 0 0;font-size:14px;line-height:1.7;color:#c7d2fe;">We kept everything exactly where you left it.</p>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 10px;font-size:14px;line-height:1.75;color:#4338ca;">Hi [First Name], jump back in and continue your campaigns without setup friction.</p>
                <p style="margin:0;font-size:14px;line-height:1.75;color:#4338ca;">Re-activate this week and we’ll include priority onboarding support.</p>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#4f46e5;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 22px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">Resume My Account</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "modern_event_invite_chic": {
        "label": "Modern Event Invite Chic",
        "subject": "Invitation: Founder Circle Evening",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#fafaf9;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fafaf9;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #e7e5e4;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:26px;background:linear-gradient(135deg,#0c0a09 0%,#44403c 100%);color:#fff;text-align:center;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#d6d3d1;">Private Invite</p>
                <h2 style="margin:10px 0 0;font-size:32px;line-height:1.1;">Founder Circle Evening</h2>
                <p style="margin:10px 0 0;font-size:14px;color:#e7e5e4;">{{event_date}} • {{event_city}}</p>
              </td></tr>
              <tr><td style="padding:22px 24px;text-align:center;">
                <p style="margin:0 0 10px;font-size:14px;line-height:1.75;color:#44403c;">An intimate evening of operator insights, strategic networking, and practical growth conversations.</p>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px auto 0;"><tr><td style="background:#111827;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 22px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">RSVP Now</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
    "modern_case_study_story": {
        "label": "Modern Case Study Story",
        "subject": "How Northlane cut CAC by 27% in 60 days",
        "raw_html": """
        <html><body style="margin:0;padding:0;background:#f8fafc;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f8fafc;padding:26px 10px;font-family:Arial,Helvetica,sans-serif;">
          <tr><td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border:1px solid #e2e8f0;border-radius:16px;overflow:hidden;">
              <tr><td style="padding:24px;background:#0f172a;color:#fff;">
                <p style="margin:0;font-size:11px;letter-spacing:.1em;text-transform:uppercase;color:#94a3b8;">Case Study</p>
                <h2 style="margin:10px 0 0;font-size:30px;line-height:1.12;">Northlane cut CAC by 27%</h2>
              </td></tr>
              <tr><td style="padding:22px 24px;">
                <p style="margin:0 0 10px;font-size:14px;line-height:1.75;color:#334155;">In just 60 days, Northlane rebuilt their outbound and lifecycle strategy using focused segmentation and cleaner messaging.</p>
                <div style="padding:14px;border:1px solid #cbd5e1;border-radius:12px;background:#f8fafc;margin-bottom:10px;"><strong style="font-size:13px;color:#0f172a;">Challenge</strong><p style="margin:8px 0 0;font-size:13px;color:#475569;line-height:1.65;">Rising acquisition costs and low campaign consistency.</p></div>
                <div style="padding:14px;border:1px solid #cbd5e1;border-radius:12px;background:#f8fafc;margin-bottom:10px;"><strong style="font-size:13px;color:#0f172a;">Approach</strong><p style="margin:8px 0 0;font-size:13px;color:#475569;line-height:1.65;">Unified templates, triggered follow-ups, and weekly optimization reviews.</p></div>
                <div style="padding:14px;border:1px solid #cbd5e1;border-radius:12px;background:#f8fafc;"><strong style="font-size:13px;color:#0f172a;">Outcome</strong><p style="margin:8px 0 0;font-size:13px;color:#475569;line-height:1.65;">CAC -27%, qualified replies +31%, and faster sales handoff.</p></div>
                <table role="presentation" cellpadding="0" cellspacing="0" style="margin:16px 0 0;"><tr><td style="background:#0ea5e9;border-radius:999px;"><a href="#" style="display:inline-block;padding:11px 22px;color:#fff;font-size:14px;font-weight:700;text-decoration:none;">Read Full Story</a></td></tr></table>
              </td></tr>
            </table>
          </td></tr>
        </table>
        </body></html>
        """,
    },
}

# Gallery-friendly aliases for the public Email Templates page.
EMAIL_TEMPLATE_PRESETS["welcome_to_falayn"] = {
    **EMAIL_TEMPLATE_PRESETS["falayn_jobseeker_welcome"],
    "label": "Welcome to Falayn",
    "subject": "Welcome to Falayn - your account is ready",
}

EMAIL_TEMPLATE_PRESETS["follow_up_email"] = {
    **EMAIL_TEMPLATE_PRESETS["falayn_job_application_followup"],
    "label": "Follow-Up Email",
    "subject": "Just following up on our conversation",
}

EMAIL_TEMPLATE_PRESETS["job_application_acknowledgement"] = {
    **EMAIL_TEMPLATE_PRESETS["falayn_job_application_thank_you"],
    "label": "Job Application Acknowledgement",
    "subject": "We received your application",
}

EMAIL_TEMPLATE_PRESETS["interview_invitation"] = {
    **EMAIL_TEMPLATE_PRESETS["falayn_jobseeker_interview_invite"],
    "label": "Interview Invitation",
    "subject": "Interview invitation for [Job Title]",
}

EMAIL_TEMPLATE_PRESETS["interview_reminder"] = {
    **EMAIL_TEMPLATE_PRESETS["appointment_reminder"],
    "label": "Interview Reminder",
    "subject": "Reminder: your interview is coming up",
}

EMAIL_TEMPLATE_PRESETS["job_offer_email"] = {
    **EMAIL_TEMPLATE_PRESETS["falayn_recruiter_shortlist_update"],
    "label": "Job Offer Email",
    "subject": "Your offer from Falayn is ready",
}

EMAIL_TEMPLATE_PRESETS["candidate_rejection_email"] = {
    **EMAIL_TEMPLATE_PRESETS["falayn_recruiter_feedback_request"],
    "label": "Candidate Rejection Email",
    "subject": "Update on your application",
}

EMAIL_TEMPLATE_PRESETS["password_reset_email"] = {
    **EMAIL_TEMPLATE_PRESETS["modern_invoice_notice_pro"],
    "label": "Password Reset Email",
    "subject": "Reset your password",
}

EMAIL_TEMPLATE_PRESETS["account_verification_email"] = {
    **EMAIL_TEMPLATE_PRESETS["canva_finbank_account_ready"],
    "label": "Account Verification Email",
    "subject": "Verify your Falayn account",
}

# Imported-template aliases (kept as separate selectable presets).
EMAIL_TEMPLATE_PRESETS["finbank_xhtml_imported"] = {
    **EMAIL_TEMPLATE_PRESETS["canva_finbank_account_ready"],
    "label": "FinBank XHTML Imported",
    "subject": "Your account is ready (Imported XHTML)",
}

# User-requested imports (same XHTML content with separate selectable cards).
EMAIL_TEMPLATE_PRESETS["finbank_user_template_1"] = {
    **EMAIL_TEMPLATE_PRESETS["canva_finbank_account_ready"],
    "label": "FinBank Template 1",
    "subject": "Your account is ready",
}
EMAIL_TEMPLATE_PRESETS["finbank_user_template_2"] = {
    **EMAIL_TEMPLATE_PRESETS["canva_finbank_account_ready"],
    "label": "FinBank Template 2",
    "subject": "Your account is ready",
}
EMAIL_TEMPLATE_PRESETS["finbank_user_template_3"] = {
    **EMAIL_TEMPLATE_PRESETS["canva_finbank_account_ready"],
    "label": "FinBank Template 3",
    "subject": "Your account is ready",
}

EMAIL_TEMPLATE_PRESETS["streamline_winback_offer"] = {
    "label": "Subscription Win-Back",
    "subject": "We'll save you a seat.",
    "raw_html": """
    <html><body style="margin:0;padding:0;background:#f3f4f6;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;padding:22px 10px;font-family:Arial,Helvetica,sans-serif;">
      <tr><td align="center">
        <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="width:100%;max-width:620px;background:#ffffff;border-radius:0;overflow:hidden;border:1px solid #e5e7eb;">
          <tr><td style="padding:18px 22px;background:#000000;text-align:center;color:#ffffff;font-size:34px;line-height:1.1;font-weight:700;">
            <span style="font-weight:400;">Streamline</span><span style="font-weight:800;">Systems</span>
          </td></tr>
          <tr><td style="padding:30px 28px 22px;text-align:center;">
            <h1 style="margin:0;color:#2f2c4b;font-size:54px;line-height:1.08;font-family:Georgia,'Times New Roman',serif;">We'll save you a seat.</h1>
            <div style="margin:24px auto 18px;width:76%;height:2px;background:#c9ced6;"></div>
            <p style="margin:0;font-size:20px;line-height:1.6;color:#111827;">
              We're sorry to see you go, but we understand.<br/>
              Your subscription with <strong>Streamline Systems</strong> has been canceled, but if you ever decide to return, we'll be ready to help you pick up where you left off.
            </p>
            <div style="margin:18px auto 0;width:42px;height:42px;border-radius:999px;background:#000;color:#fff;display:grid;place-items:center;font-size:26px;line-height:1;">&#8595;</div>
          </td></tr>
          <tr><td style="padding:22px 28px;background:#000000;">
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
              <tr>
                <td width="42%" style="vertical-align:middle;padding-right:14px;">
                  <div style="width:100%;height:190px;border-radius:10px;background:radial-gradient(circle at 20% 78%, rgba(37,99,235,.55) 0%, rgba(0,0,0,0) 55%), radial-gradient(circle at 72% 28%, rgba(239,68,68,.42) 0%, rgba(0,0,0,0) 46%), linear-gradient(135deg,#0b1220 0%,#0a0a0a 100%);"></div>
                </td>
                <td width="58%" style="vertical-align:middle;color:#ffffff;">
                  <h2 style="margin:0 0 10px;font-size:60px;line-height:1.03;font-family:Georgia,'Times New Roman',serif;">Come back<br/>&amp; save 30%</h2>
                  <p style="margin:0;font-size:20px;line-height:1.55;color:#f3f4f6;">If you rejoin within the next 14 days, you'll receive 30% off your first 3 months plus priority onboarding to get you up and running fast.</p>
                </td>
              </tr>
            </table>
          </td></tr>
          <tr><td style="padding:16px 22px;background:#ffffff;text-align:center;">
            <a href="#" style="display:inline-block;padding:12px 26px;border:2px solid #b8bec8;color:#111827;text-decoration:none;font-size:16px;font-weight:600;background:#fff;">Restart subscription</a>
          </td></tr>
        </table>
      </td></tr>
    </table>
    </body></html>
    """,
}

def get_template_preset(template_key: str):
    key = (template_key or "").strip().lower()
    preset = EMAIL_TEMPLATE_PRESETS.get(key)
    if not preset:
        return None

    body_html = _extract_body_html(preset.get("raw_html", ""))
    body_html = _strip_outer_canvas(body_html)
    body_html = _normalize_template_canvas(body_html)

    return {
        "key": key,
        "label": preset.get("label", key),
        "subject": preset.get("subject", ""),
        "body_html": body_html,
    }


def list_template_presets():
    items = []
    seen = set()
    for key, preset in EMAIL_TEMPLATE_PRESETS.items():
        label = str(preset.get("label", key) or key)
        subject = str(preset.get("subject", "") or "")
        dedupe_key = (label.strip().lower(), subject.strip().lower())
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        items.append(
            {
                "key": key,
                "label": label,
                "subject": subject,
            }
        )
    items.sort(key=lambda row: str(row.get("label", "")).lower())
    return items
