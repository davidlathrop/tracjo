"""Notification subscriptions and watches (ported from
``trac.notification.model``).

Both models keep Trac's tables, ``notify_subscription`` and
``notify_watch``. A subscription belongs to a user or to an anonymous
visitor, identified as in Trac by a session id (``sid``) and an
``authenticated`` flag: the sid is the user name of a user (``authenticated``
is 1) or the key of the anonymous Django session of a visitor
(``authenticated`` is 0).

Trac's model objects are dictionaries of the column values, read with
``subscription['class']``; these models are read the same way, and also as
ordinary Django models (``subscription.class_name``). Trac's class methods
taking an ``env`` are class methods without it. Two are renamed, because
Django's ``delete()`` deletes one row and takes no rule id:
``Subscription.delete(env, rule_id, ...)`` is `Subscription.remove` and
``Watch.delete(env, watch_id)`` is `Watch.remove`.
"""

from django.db import models, transaction

from tracjo.core.fields import UTimestampField
from tracjo.utils import as_int
from tracjo.utils.datefmt import datetime_now, utc

__all__ = ["Subscription", "Watch"]

#: Trac's names for the columns, and those of the model fields.
_FIELD_NAMES = {"class": "class_name"}


def _field_name(name):
    """Return the model field holding Trac's column `name` (``'class'`` and
    ``'class_'`` both name `class_name`)."""
    if name.endswith("_"):
        name = name[:-1]
    return _FIELD_NAMES.get(name, name)


def _filter(model, order=None, **kwargs):
    """Return the rows matching Trac's ``_find`` conditions, as a queryset.

    The keyword arguments are column names (``class_`` for ``class``);
    `order` is a column name or a sequence of them.
    """
    conditions = {}
    for name, value in kwargs.items():
        if name == "authenticated":
            value = int(value)
        conditions[_field_name(name)] = value
    queryset = model.objects.filter(**conditions)
    if order:
        if not isinstance(order, (tuple, list)):
            order = (order,)
        queryset = queryset.order_by(*(_field_name(name) for name in order))
    return queryset


class _TracRow(models.Model):
    """Read and change the columns as Trac's model objects do:
    ``model['class']``, ``model['sid'] = ...``."""

    class Meta:
        abstract = True

    #: Trac's names of the columns.
    fields = ()

    def __getitem__(self, name):
        if name not in self.fields:
            raise KeyError(name)
        return getattr(self, _field_name(name))

    def __setitem__(self, name, value):
        if name not in self.fields:
            raise KeyError(name)
        setattr(self, _field_name(name), value)


class Subscription(_TracRow):
    """A subscription rule: ``sid`` wants (``adverb`` ``'always'``) or does
    not want (``'never'``) the notifications that the subscriber component
    named ``class`` finds for it, delivered by ``distributor`` in
    ``format``. The rules of a sid for a distributor are applied in the
    order of their ``priority``, 1 first."""

    time = UTimestampField(null=True)
    changetime = UTimestampField(null=True)
    # Trac's columns are nullable, and SQL written for Trac relies on it.
    class_name = models.CharField(  # noqa: DJ001
        max_length=255, null=True, db_column="class"
    )
    sid = models.CharField(max_length=255, null=True)  # noqa: DJ001
    authenticated = models.IntegerField(null=True)
    distributor = models.TextField(null=True)  # noqa: DJ001
    format = models.TextField(null=True)  # noqa: DJ001
    priority = models.IntegerField(null=True)
    adverb = models.TextField(null=True)  # noqa: DJ001

    class Meta:
        db_table = "notify_subscription"
        indexes = [
            models.Index(
                fields=["sid", "authenticated"], name="notify_subscription_sid_idx"
            ),
            models.Index(fields=["class_name"], name="notify_subscription_class_idx"),
        ]

    fields = (
        "id",
        "sid",
        "authenticated",
        "distributor",
        "format",
        "priority",
        "adverb",
        "class",
    )

    def __str__(self):
        return f"{self.sid}: {self.adverb} {self.class_name} ({self.distributor})"

    def __repr__(self):
        values = " ".join(f"{name}={self[name]!r}" for name in self.fields)
        return f"<{type(self).__name__} {values}>"

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        sub = super().from_db(db, field_names, values, **kwargs)
        # As Trac reads the rows (`Subscription._from_database`).
        loaded = sub.__dict__
        if "authenticated" in loaded:
            sub.authenticated = int(sub.authenticated or 0)
        if "format" in loaded:
            sub.format = sub.format or None
        if "priority" in loaded:
            sub.priority = int(sub.priority or 0)
        return sub

    @classmethod
    def add(cls, subscription):
        """Store a new subscription and return its id.

        `subscription` is a mapping (or a `Subscription`) giving ``sid``,
        ``authenticated``, ``distributor``, ``format``, ``adverb`` and
        ``class``. Its ``id`` and ``priority`` are ignored: the rule comes
        after the existing rules of the sid for the distributor.
        """
        with transaction.atomic():
            priority = (
                len(
                    cls.find_by_sid_and_distributor(
                        subscription["sid"],
                        subscription["authenticated"],
                        subscription["distributor"],
                    )
                )
                + 1
            )
            now = datetime_now(utc)
            row = cls.objects.create(
                time=now,
                changetime=now,
                sid=subscription["sid"],
                authenticated=int(subscription["authenticated"]),
                distributor=subscription["distributor"],
                format=subscription["format"] or None,
                priority=int(priority),
                adverb=subscription["adverb"],
                class_name=subscription["class"],
            )
            return row.id

    @classmethod
    def remove(cls, rule_id, sid=None, authenticated=None):
        """Delete the subscription `rule_id`, which must belong to `sid`
        if `sid` or `authenticated` is given, and renumber the remaining
        rules of its sid for its distributor (Trac's
        ``Subscription.delete``)."""
        with transaction.atomic():
            sub = cls._find_rule(rule_id, sid, authenticated)
            if sub is None:
                return
            cls.objects.filter(id=sub.id).delete()
            subs = cls.find_by_sid_and_distributor(
                sub.sid, sub.authenticated, sub.distributor
            )
            cls._renumber(subs)

    @classmethod
    def move(cls, rule_id, priority, sid=None, authenticated=None):
        """Give the subscription `rule_id` the position `priority` among
        the rules of its sid for its distributor, which must belong to
        `sid` if `sid` or `authenticated` is given."""
        with transaction.atomic():
            sub = cls._find_rule(rule_id, sid, authenticated)
            if sub is None:
                return
            subs = cls.find_by_sid_and_distributor(
                sub.sid, sub.authenticated, sub.distributor
            )
            if not (1 <= priority <= len(subs)):
                return
            idx = next((i for i, other in enumerate(subs) if other.id == sub.id), None)
            if idx is None:
                return
            subs.insert(priority - 1, subs.pop(idx))
            cls._renumber(subs)

    @classmethod
    def replace_all(cls, sid, authenticated, subscriptions):
        """Make `subscriptions`, a sequence of mappings giving
        ``distributor``, ``format``, ``adverb`` and ``class``, the rules of
        the sid, in that order. Existing rows are reused for the same
        distributor and class."""
        authenticated = int(authenticated)
        with transaction.atomic():
            ids_map = {}
            for id_, distributor, class_ in cls.objects.filter(
                sid=sid, authenticated=authenticated
            ).values_list("id", "distributor", "class_name"):
                ids_map.setdefault((distributor, class_), []).append(id_)
            for ids in ids_map.values():
                ids.sort(reverse=True)

            priorities = {}
            now = datetime_now(utc)
            for sub in subscriptions:
                distributor = sub["distributor"]
                priorities.setdefault(distributor, 0)
                priorities[distributor] += 1
                prio = priorities[distributor]
                key = (distributor, sub["class"])
                values = {
                    "changetime": now,
                    "distributor": sub["distributor"],
                    "format": sub["format"] or None,
                    "priority": prio,
                    "adverb": sub["adverb"],
                    "class_name": sub["class"],
                }
                if ids_map.get(key):
                    cls.objects.filter(id=ids_map[key].pop()).update(**values)
                else:
                    cls.objects.create(
                        time=now, sid=sid, authenticated=authenticated, **values
                    )

            delete_ids = [id_ for ids in ids_map.values() for id_ in ids]
            if delete_ids:
                cls.objects.filter(id__in=delete_ids).delete()

    @classmethod
    def update_format_by_distributor_and_sid(
        cls, distributor, sid, authenticated, format
    ):
        """Set the format of all the rules of the sid for `distributor`."""
        cls.objects.filter(
            distributor=distributor, sid=sid, authenticated=int(authenticated)
        ).update(format=format or None)

    @classmethod
    def _find(cls, order=None, **kwargs):
        """Yield the subscriptions whose columns have the values given as
        keyword arguments (``class_`` for ``class``), ordered by the
        column or columns `order`."""
        yield from _filter(cls, order, **kwargs)

    @classmethod
    def _find_rule(cls, rule_id, sid=None, authenticated=None):
        """Return the subscription `rule_id`, provided that it belongs to
        `sid` when `sid` or `authenticated` is given, or `None`."""
        rule_id = as_int(rule_id)
        if rule_id is None:
            return None
        kwargs = {"id": rule_id}
        if sid is not None or authenticated is not None:
            kwargs["sid"] = sid
            kwargs["authenticated"] = 1 if authenticated else 0
        return next(cls._find(**kwargs), None)

    @classmethod
    def _renumber(cls, subs):
        """Give the subscriptions `subs` the priorities 1, 2, 3... in that
        order, writing those that change."""
        now = datetime_now(utc)
        for new_priority, sub in enumerate(subs, 1):
            if new_priority != sub.priority:
                cls.objects.filter(id=sub.id).update(
                    priority=new_priority, changetime=now
                )

    @classmethod
    def find_by_sid_and_distributor(cls, sid, authenticated, distributor):
        return list(
            cls._find(
                sid=sid,
                authenticated=authenticated,
                distributor=distributor,
                order="priority",
            )
        )

    @classmethod
    def find_by_sids_and_class(cls, uids, class_):
        """uids should be a collection to tuples (sid, auth)"""
        subs = []
        for sid, authenticated in uids:
            subs.extend(
                cls._find(
                    class_=class_,
                    sid=sid,
                    authenticated=authenticated,
                    order="priority",
                )
            )
        return subs

    @classmethod
    def find_by_class(cls, class_):
        return list(cls._find(class_=class_))

    def subscription_tuple(self):
        """Return the subscription as `INotificationSubscriber.matches`
        yields it: ``(class, distributor, sid, authenticated, address,
        format, priority, adverb)``, without an address."""
        return (
            self.class_name,
            self.distributor,
            self.sid,
            self.authenticated,
            None,
            self.format or None,
            int(self.priority),
            self.adverb,
        )

    def _update_priority(self):
        type(self).objects.filter(id=self.id).update(
            changetime=datetime_now(utc), priority=int(self.priority)
        )


class Watch(_TracRow):
    """A resource that a sid watches through the subscriber component
    named ``class``: the ``target`` of ``realm`` (a ticket number, a wiki
    page name...)."""

    sid = models.CharField(max_length=255, null=True)  # noqa: DJ001
    authenticated = models.IntegerField(null=True)
    class_name = models.CharField(  # noqa: DJ001
        max_length=255, null=True, db_column="class"
    )
    realm = models.CharField(max_length=255, null=True)  # noqa: DJ001
    target = models.CharField(max_length=255, null=True)  # noqa: DJ001

    class Meta:
        db_table = "notify_watch"
        indexes = [
            models.Index(
                fields=["sid", "authenticated", "class_name"],
                name="notify_watch_sid_idx",
            ),
            models.Index(
                fields=["class_name", "realm", "target"],
                name="notify_watch_class_idx",
            ),
        ]

    fields = ("id", "sid", "authenticated", "class", "realm", "target")

    def __str__(self):
        return f"{self.sid}: {self.class_name} {self.realm}:{self.target}"

    def __repr__(self):
        values = " ".join(f"{name}={self[name]!r}" for name in self.fields)
        return f"<{type(self).__name__} {values}>"

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        watch = super().from_db(db, field_names, values, **kwargs)
        if "authenticated" in watch.__dict__:
            watch.authenticated = int(watch.authenticated or 0)
        return watch

    @classmethod
    def add(cls, sid, authenticated, class_, realm, targets):
        """Watch each of `targets` of `realm`."""
        with transaction.atomic():
            for target in targets:
                cls.objects.create(
                    sid=sid,
                    authenticated=int(authenticated),
                    class_name=class_,
                    realm=realm,
                    target=target,
                )

    @classmethod
    def remove(cls, watch_id):
        """Delete the watch `watch_id` (Trac's ``Watch.delete``)."""
        watch_id = as_int(watch_id)
        if watch_id is not None:
            cls.objects.filter(id=watch_id).delete()

    @classmethod
    def delete_by_sid_and_class(cls, sid, authenticated, class_):
        cls.objects.filter(
            sid=sid, authenticated=int(authenticated), class_name=class_
        ).delete()

    @classmethod
    def delete_by_class_realm_and_target(cls, class_, realm, target):
        # Trac 1.6 passes realm and class the wrong way round.
        cls.objects.filter(class_name=class_, realm=realm, target=target).delete()

    @classmethod
    def _find(cls, order=None, **kwargs):
        """Yield the watches whose columns have the values given as keyword
        arguments (``class_`` for ``class``), ordered by the column or
        columns `order`."""
        yield from _filter(cls, order, **kwargs)

    @classmethod
    def find_by_sid_and_class(cls, sid, authenticated, class_):
        return list(
            cls._find(
                sid=sid, authenticated=authenticated, class_=class_, order="target"
            )
        )

    @classmethod
    def find_by_sid_class_realm_and_target(
        cls, sid, authenticated, class_, realm, target
    ):
        # Trac 1.6 ignores `target` here.
        return list(
            cls._find(
                sid=sid,
                authenticated=authenticated,
                class_=class_,
                realm=realm,
                target=target,
                order="target",
            )
        )

    @classmethod
    def find_by_class_realm_and_target(cls, class_, realm, target):
        return list(cls._find(class_=class_, realm=realm, target=target))

    @classmethod
    def find_by_class_and_realm(cls, class_, realm):
        return list(cls._find(class_=class_, realm=realm))
