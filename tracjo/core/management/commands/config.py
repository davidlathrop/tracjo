from django.utils.translation import gettext as _

from tracjo.core.config import config
from tracjo.core.management.base import AdminCommandError, SubcommandCommand
from tracjo.utils import as_bool


class Command(SubcommandCommand):
    help = "Read and change the project configuration (Trac's trac.ini)."

    def add_subcommands(self, subparsers):
        get = subparsers.add_parser("get", help="Get the value of the given option")
        get.add_argument("section")
        get.add_argument("option")

        set_ = subparsers.add_parser("set", help="Set the value for the given option")
        set_.add_argument("section")
        set_.add_argument("option")
        set_.add_argument("value")

        remove = subparsers.add_parser(
            "remove", help="Remove the specified option or section"
        )
        remove.add_argument("section")
        remove.add_argument("option", nargs="?")

    # -- completion (Trac's ConfigurationAdmin._complete_config)

    def complete_get(self, args):
        if len(args) == 1:
            return config.sections(empty=True)
        elif len(args) == 2:
            return [name for (name, value) in config[args[0]].options()]

    complete_set = complete_remove = complete_get

    def do_get(self, section, option, **options):
        if not config.has_option(section, option):
            raise AdminCommandError(
                _("Option '%(option)s' doesn't exist in section '%(section)s'")
                % {"option": option, "section": section}
            )
        self.printout(config.get(section, option))

    def do_set(self, section, option, value, **options):
        config.set(section, option, value)
        if section == "components" and as_bool(value):
            config.set_defaults(component=option)
        config.save()

    def do_remove(self, section, option=None, **options):
        if option and not config.has_option(section, option):
            raise AdminCommandError(
                _("Option '%(option)s' doesn't exist in section '%(section)s'")
                % {"option": option, "section": section}
            )
        if section not in config:
            raise AdminCommandError(
                _("Section '%(section)s' doesn't exist") % {"section": section}
            )
        config.remove(section, option)
        config.save()
