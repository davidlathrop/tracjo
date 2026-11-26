"""Options describing the project and the site as a whole (the
``[project]`` and ``[trac]`` options that ``trac.env.Environment`` declares
in Trac)."""

from django.utils.translation import gettext_noop as N_

from .components import Component
from .config import BoolOption, ConfigSection, IntOption, Option

__all__ = ["ProjectInfo", "project"]


class ProjectInfo(Component):
    """Gives access to the options describing the project."""

    required = True

    components_section = ConfigSection(
        "components",
        """Enable or disable components provided by Tracjo and plugins.
        The component to enable/disable is specified by the option name.
        The enabled state is determined by the option value: setting
        the value to `enabled` or `on` will enable the component, any
        other value (typically `disabled` or `off`) will disable the
        component.

        The option name is either the fully qualified name of the
        component or the module/package prefix of the component. The
        former enables/disables a specific component, while the latter
        enables/disables any component in the specified package/module.

        Consider the following configuration snippet:
        {{{#!ini
        [components]
        tracjo.tickets.report.ReportModule = disabled
        acct_mgr.* = enabled
        }}}

        The first option tells Tracjo to disable the
        [TracReports report module].
        The second option instructs Tracjo to enable all components in
        the `acct_mgr` package. The trailing wildcard is required for
        module/package matching.

        To view the list of active components, go to the ''Plugins''
        section of ''About Trac'' (requires `CONFIG_VIEW`
        [TracPermissions permission]).

        See also: TracPlugins
        """,
    )

    base_url = Option(
        "trac",
        "base_url",
        "",
        """Base URL of the Trac site.

        This is used to produce documents outside of the web browsing
        context, such as URLs in notification e-mails that point to
        Trac resources.
        """,
    )

    base_url_for_redirect = BoolOption(
        "trac",
        "use_base_url_for_redirect",
        False,
        """Optionally use `[trac] base_url` for redirects.

        In some configurations, usually involving running Trac behind
        a HTTP proxy, Trac can't automatically reconstruct the URL
        that is used to access it. You may need to use this option to
        force Trac to use the `base_url` setting also for
        redirects. This introduces the obvious limitation that this
        environment will only be usable when accessible from that URL,
        as redirects are frequently used.
        """,
    )

    anonymous_session_lifetime = IntOption(
        "trac",
        "anonymous_session_lifetime",
        "90",
        """Lifetime of the anonymous session, in days.

        Set the option to 0 to disable purging old anonymous sessions.
        """,
    )

    name = Option("project", "name", "My Project", """Name of the project.""")

    description = Option(
        "project",
        "descr",
        "My example project",
        """Short description of the project.""",
    )

    url = Option(
        "project",
        "url",
        "",
        """URL of the project web site.

        This is usually the domain in which the `base_url` resides.
        For example, the project URL might be !https://myproject.com,
        with the Trac site (`base_url`) residing at either
        !https://trac.myproject.com or !https://myproject.com/trac.
        The project URL is added to the footer of notification e-mails.
        """,
    )

    admin = Option(
        "project", "admin", "", """E-Mail address of the project's administrator."""
    )

    admin_trac_url = Option(
        "project",
        "admin_trac_url",
        ".",
        """Base URL of a Trac instance where errors in this Trac
        should be reported.

        This can be an absolute or relative URL, or '.' to reference
        this Trac instance. An empty value will disable the reporting
        buttons.
        """,
    )

    footer = Option(
        "project",
        "footer",
        N_(
            "Visit the Trac open source project at<br />"
            '<a href="https://trac.edgewall.org/">'
            "https://trac.edgewall.org/</a>"
        ),
        """Page footer text (right-aligned).""",
    )

    icon = Option(
        "project", "icon", "common/trac.ico", """URL of the icon of the project."""
    )


class _ProjectProxy:
    """Lazy access to the `ProjectInfo` singleton: ``project.name``."""

    def __getattr__(self, name):
        return getattr(ProjectInfo(), name)


#: Shortcut to the project options: ``project.name``, ``project.base_url``...
project = _ProjectProxy()
