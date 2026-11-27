"""The search page (ported from ``trac.search.web_ui``).

``/search`` looks for the terms of a query in what the `ISearchSource`
components know about, and ``/search/opensearch`` describes the search to
browsers. A query that reads as a link (``#42``, ``WikiStart``,
``changeset:12``) is a *quick jump*: it leads straight to its target.
"""

import re

from django.http import HttpResponseBase, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.safestring import mark_safe

from tracjo.core.components import Component, ExtensionPoint
from tracjo.core.config import IntOption, ListOption
from tracjo.core.exceptions import TracError
from tracjo.perm.api import IPermissionRequestor
from tracjo.utils.datefmt import format_datetime, user_time
from tracjo.utils.html import escape, find_element, tag, unescape
from tracjo.utils.presentation import Paginator
from tracjo.utils.text import quote_query_string
from tracjo.utils.translation import _
from tracjo.web.api import INavigationContributor, IRequestHandler, handled_by
from tracjo.web.chrome import (
    accesskey,
    add_link,
    add_notice,
    add_stylesheet,
    add_warning,
    web_context,
)
from tracjo.wiki.api import IWikiSyntaxProvider
from tracjo.wiki.formatter import extract_link

from .api import ISearchSource

__all__ = ["SearchModule", "search"]

#: The content type of the OpenSearch description, as Trac sends it.
OPENSEARCH_CONTENT_TYPE = "application/opensearchdescription+xml;charset=utf-8"


class SearchModule(
    Component,
    INavigationContributor,
    IPermissionRequestor,
    IRequestHandler,
    IWikiSyntaxProvider,
):
    """Controller for the search sub-system"""

    search_sources = ExtensionPoint(ISearchSource)

    RESULTS_PER_PAGE = 10

    min_query_length = IntOption(
        "search",
        "min_query_length",
        3,
        """Minimum length of query string allowed when performing a search.
        """,
    )

    default_disabled_filters = ListOption(
        "search",
        "default_disabled_filters",
        doc="""Specifies which search filters should be disabled by
               default on the search page. This will also restrict the
               filters for the quick search function. The filter names
               defined by default components are: `wiki`, `ticket`,
               `milestone` and `changeset`.  For plugins, look for
               their implementation of the ISearchSource interface, in
               the `get_search_filters()` method, the first member of
               returned tuple. Once disabled, search filters can still
               be manually enabled by the user on the search page.
               """,
    )

    # INavigationContributor methods

    def get_active_navigation_item(self, request):
        return "search"

    def get_navigation_items(self, request):
        if "SEARCH_VIEW" in request.perm:
            yield (
                "mainnav",
                "search",
                tag.a(
                    _("Search"),
                    href=request.href.search(),
                    accesskey=accesskey(request, 4),
                ),
            )

    # IPermissionRequestor methods

    def get_permission_actions(self):
        return ["SEARCH_VIEW"]

    # IRequestHandler methods

    def process_request(self, request):
        request.perm.require("SEARCH_VIEW")

        if request.path_info == "/search/opensearch":
            return TemplateResponse(
                request, "opensearch.xml", {}, content_type=OPENSEARCH_CONTENT_TYPE
            )

        query = request.args.get("q")
        available_filters = []
        for source in self.search_sources:
            available_filters.extend(source.get_search_filters(request) or [])
        available_filters.sort(key=lambda f: f[1].lower())

        filters = self._get_selected_filters(request, available_filters)
        data = self._prepare_data(request, query, available_filters, filters)
        if query:
            noquickjump = request.args.getbool("noquickjump", False)
            quickjump = self._check_quickjump(request, noquickjump, query)
            if isinstance(quickjump, HttpResponseBase):
                # the redirect to the target of the quick jump
                return quickjump
            data["quickjump"] = quickjump
            if query.startswith("!"):
                query = query[1:]

            terms = self._parse_query(request, query)
            if terms:
                results = self._do_search(request, terms, filters)
                if results:
                    data.update(self._prepare_results(request, filters, results))
            if noquickjump and filters:
                request.prefs["search.filters"] = ",".join(filters)

        add_stylesheet(request, "common/css/search.css")
        return TemplateResponse(request, "search.html", data)

    # IWikiSyntaxProvider methods

    def get_wiki_syntax(self):
        return []

    def get_link_resolvers(self):
        yield ("search", self._format_link)

    def _format_link(self, formatter, ns, target, label):
        path, query, fragment = formatter.split_link(target)
        if path:
            href = formatter.href.search(q=path)
            if query:
                href += "&" + quote_query_string(query[1:])
        else:
            href = formatter.href.search() + quote_query_string(query)
        href += fragment
        return tag.a(label, class_="search", href=href)

    # IRequestHandler helper methods

    def _get_selected_filters(self, request, available_filters):
        """Return selected filters or the default filters if none was
        selected.
        """
        filters = [f[0] for f in available_filters if f[0] in request.args]
        if not filters:
            session_filters = request.prefs.get("search.filters")
            if session_filters:
                available_filters_dict = dict([f[0:2] for f in available_filters])
                filters = [
                    f for f in session_filters.split(",") if f in available_filters_dict
                ]
            else:
                filters = [
                    f[0]
                    for f in available_filters
                    if f[0] not in self.default_disabled_filters
                    and (len(f) < 3 or (len(f) > 2 and f[2]))
                ]
        return filters

    def _prepare_data(self, request, query, available_filters, filters):
        return {
            "filters": [
                {"name": f[0], "label": f[1], "active": f[0] in filters}
                for f in available_filters
            ],
            "query": query,
            "quickjump": None,
            "results": [],
        }

    def _check_quickjump(self, request, noquickjump, kwd):
        """Look for search shortcuts

        Returns the description of the shortcut, for the search page to
        offer it, or the redirect to its target.
        """
        # Source quickjump  FIXME: delegate to ISearchSource.search_quickjump
        quickjump_href = None
        if kwd[0] == "/":
            quickjump_href = request.href.browser(kwd)
            name = kwd
            description = _("Browse repository path %(path)s", path=kwd)
        else:
            context = web_context(request, "search")
            link = find_element(extract_link(context, kwd), "href")
            if link is not None:
                quickjump_href = link.attrib.get("href")
                name = link.children
                description = link.attrib.get("title", "")
        if quickjump_href:
            # The link is markup: its URL is what the markup stands for.
            target = unescape(quickjump_href)
            # Only automatically redirect to local quickjump links
            if not target.startswith(
                request.base_path or "/"
            ) or not url_has_allowed_host_and_scheme(target, allowed_hosts=None):
                noquickjump = True
            if noquickjump:
                return {
                    "href": quickjump_href,
                    "name": tag.em(name),
                    "description": description,
                }
            else:
                help_url = request.href.wiki("TracSearch") + "#Quicksearches"
                search_url = request.href.search([("q", kwd), ("noquickjump", 1)])
                # FIXME: use tag_
                add_notice(
                    request,
                    mark_safe(
                        _(
                            'You arrived here through the <a href="%(help_url)s">'
                            "quick-jump</a> search feature. To instead search for the "
                            "term <strong>%(term)s</strong>, click <a "
                            'href="%(search_url)s">here</a>.',
                            help_url=escape(help_url),
                            term=escape(kwd),
                            search_url=escape(search_url),
                        )
                    ),
                )
                return HttpResponseRedirect(target)

    def _get_search_terms(self, query):
        """Break apart a search query into its various search terms.

        Terms are grouped implicitly by word boundary, or explicitly by (single
        or double) quotes.
        """
        terms = []
        for term in re.split(r"""(".*?")|('.*?')|(\s+)""", query):
            if term is not None and term.strip():
                if term[0] == term[-1] and term[0] in "'\"":
                    term = term[1:-1]
                terms.append(term)
        return terms

    def _parse_query(self, request, query):
        """Parse query and refuse those which would result in a huge result set"""
        terms = self._get_search_terms(query)
        if terms and (len(terms) > 1 or len(terms[0]) >= self.min_query_length):
            return terms

        add_warning(
            request,
            _(
                "Search query too short. "
                "Query must be at least %(num)s characters long.",
                num=self.min_query_length,
            ),
        )

    def _do_search(self, request, terms, filters):
        results = []
        for source in self.search_sources:
            results.extend(source.get_search_results(request, terms, filters) or [])
        return sorted(results, key=lambda x: x[2], reverse=True)

    def _prepare_results(self, request, filters, results):
        page = request.args.getint("page", 1, min=1)
        try:
            results = Paginator(results, page - 1, self.RESULTS_PER_PAGE)
        except TracError:
            add_warning(request, _("Page %(page)s is out of range.", page=page))
            page = 1
            results = Paginator(results, page - 1, self.RESULTS_PER_PAGE)

        for idx, result in enumerate(results):
            results[idx] = {
                "href": result[0],
                "title": result[1],
                "date": user_time(request, format_datetime, result[2]),
                "author": result[3],
                "excerpt": result[4],
            }

        search_args = [("q", request.args.get("q")), ("noquickjump", "1")]
        search_args.extend((filter_, "on") for filter_ in filters)

        pagedata = []
        shown_pages = results.get_shown_pages(21)
        for shown_page in shown_pages:
            page_href = request.href.search(search_args, page=shown_page)
            pagedata.append(
                [
                    page_href,
                    None,
                    str(shown_page),
                    _("Page %(num)d", num=shown_page),
                ]
            )

        fields = ["href", "class", "string", "title"]
        results.shown_pages = [dict(zip(fields, p, strict=True)) for p in pagedata]

        results.current_page = {
            "href": None,
            "class": "current",
            "string": str(results.page + 1),
            "title": None,
        }

        if results.has_next_page:
            next_href = request.href.search(search_args, page=page + 1)
            add_link(request, "next", next_href, _("Next Page"))

        if results.has_previous_page:
            prev_href = request.href.search(search_args, page=page - 1)
            add_link(request, "prev", prev_href, _("Previous Page"))

        page_href = request.href.search(search_args)
        return {"results": results, "page_href": page_href}


@handled_by(SearchModule)
def search(request):
    """``/search`` and ``/search/opensearch``."""
    return SearchModule().process_request(request)
