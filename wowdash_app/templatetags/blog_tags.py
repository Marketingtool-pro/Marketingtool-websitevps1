from django import template
from wowdash_app.models import Blog

register = template.Library()

@register.filter(name='blog_count')
def blog_count(category):
    """
    Returns the count of published blog posts in a given category
    """
    return Blog.objects.filter(category=category, is_published=True).count()


@register.simple_tag
def related_ring(post, limit=4):
    """
    SEO: the next `limit` published posts in the same category, in a fixed ring.
    Every post links to the posts after it, so each article gets crawlable
    internal links instead of only being reachable through /blog/?page=N.
    """
    posts = list(Blog.objects.filter(category=post.category, is_published=True)
                 .only('id', 'title', 'slug').order_by('created_at', 'id'))
    ids = [p.id for p in posts]
    if post.id not in ids:
        return posts[:limit]
    i = ids.index(post.id)
    return (posts[i + 1:] + posts[:i])[:limit]


_LANDING_CATEGORY = {
    '/blog/ai-marketing-agents/': 'AI Marketing Agents',
    '/blog/ecommerce-tools/': 'E-commerce/Shopify Tools',
    '/blog/analytics-platform/': 'Analytics Platform',
    '/blog/content-writing/': 'Content Writing Tools',
    '/blog/creative-ads/': 'Creative & Ads Tools',
    '/blog/seo-tools/': 'SEO Tools',
    '/blog/ppc-tools/': 'Optimization & PPC',
}


@register.simple_tag
def landing_posts(path):
    """Published posts for a /blog/<topic>/ landing page (newest first)."""
    qs = Blog.objects.filter(is_published=True).only('id', 'title', 'slug', 'excerpt')
    category = _LANDING_CATEGORY.get(path)
    if category:
        return qs.filter(category=category).order_by('-created_at')
    return qs.order_by('-created_at')[:6]
