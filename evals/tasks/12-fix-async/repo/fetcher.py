import asyncio


async def fetch(url, delay=0.2):
    """Stand-in for a network call."""
    await asyncio.sleep(delay)
    return f"content of {url}"


async def fetch_all(urls):
    results = []
    for url in urls:
        results.append(fetch(url))
    return results
