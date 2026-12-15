from django.urls import path, re_path

from . import oauth, web_ui

urlpatterns = [
    path("mcp", web_ui.endpoint, name="mcp"),
    path("mcp/authorize", oauth.authorize, name="mcp-authorize"),
    path("mcp/token", oauth.token, name="mcp-token"),
    path("mcp/register", oauth.register, name="mcp-register"),
    path("mcp/revoke", oauth.revoke_token, name="mcp-revoke"),
    # Applications insert these prefixes before the path of the endpoint and
    # of the authorization server, or before nothing.
    re_path(
        r"^\.well-known/oauth-protected-resource(?:/mcp)?$", oauth.resource_metadata
    ),
    re_path(
        r"^\.well-known/(?:oauth-authorization-server|openid-configuration)$",
        oauth.server_metadata,
    ),
]
