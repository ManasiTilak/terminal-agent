def paginate(items, page, per_page):
    """Return the items on a 1-based ``page`` of size ``per_page``.

    Pages past the end are empty. ``page`` and ``per_page`` must be at least 1,
    otherwise ValueError is raised.
    """
    if page < 1 or per_page < 1:
        raise ValueError("page and per_page must be >= 1")
    start = (page - 1) * per_page
    return items[start : start + per_page]


def page_count(total, per_page):
    """Number of pages needed for ``total`` items."""
    if per_page < 1:
        raise ValueError("per_page must be >= 1")
    return (total + per_page - 1) // per_page
