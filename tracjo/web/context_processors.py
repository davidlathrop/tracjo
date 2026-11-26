from .chrome import Chrome

__all__ = ["trac"]


def trac(request):
    """Add the variables Trac's templates rely on: ``chrome``, ``project``,
    ``trac``, ``href``, ``abs_href``, ``perm``, ``authname``, ``req``...

    See `tracjo.web.chrome.Chrome.populate_data`.
    """
    if not hasattr(request, "chrome"):
        # The request did not go through TracRequestMiddleware.
        return {}
    return Chrome().populate_data(request)
