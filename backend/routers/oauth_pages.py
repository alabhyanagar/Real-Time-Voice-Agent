"""Human-readable OAuth popup pages.

The connect flow opens in a browser popup, so failures there must be a
readable page with next steps — never a raw JSON error dump.
"""

import html

from fastapi.responses import HTMLResponse


def oauth_error_page(provider: str, message: str, *, status_code: int = 400) -> HTMLResponse:
    safe_provider = html.escape(provider)
    safe_message = html.escape(message)
    return HTMLResponse(
        status_code=status_code,
        content=f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{safe_provider} connection unavailable</title></head>
<body style="font-family:system-ui,sans-serif;background:#020617;color:#e2e8f0;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;">
  <div style="text-align:center;padding:24px;border:1px solid #7f1d1d;border-radius:12px;background:#0f172a;max-width:420px;">
    <h2 style="margin:0 0 8px;color:#fda4af;">{safe_provider} is not connected</h2>
    <p style="margin:0 0 12px;font-size:14px;color:#94a3b8;">{safe_message}</p>
    <p style="margin:0;font-size:13px;color:#64748b;">You can close this window and return to the Voice Agent.</p>
  </div>
</body></html>""",
    )


def oauth_connected_page(provider: str, message_type: str) -> HTMLResponse:
    safe_provider = html.escape(provider)
    return HTMLResponse(content=f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>{safe_provider} Connected</title></head>
<body style="font-family:system-ui,sans-serif;background:#020617;color:#e2e8f0;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;">
  <div style="text-align:center;padding:24px;border:1px solid #334155;border-radius:12px;background:#0f172a;">
    <h2 style="margin:0 0 8px;color:#22d3ee;">{safe_provider} Connected</h2>
    <p style="margin:0;font-size:14px;color:#94a3b8;">You can close this tab and return to the Voice Agent.</p>
  </div>
  <script>
    if (window.opener) {{
      window.opener.postMessage({{ type: "{message_type}" }}, window.location.origin);
      setTimeout(() => window.close(), 1200);
    }}
  </script>
</body>
</html>""")
