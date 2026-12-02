import json
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import Mock, patch

import requests
from flask import Flask

import mia_brands as feeds


def html_for(posts):
    payload = '3:' + json.dumps(['$', 'main', None, {'initialPosts': posts}]) + '\n'
    # Next.js may split one record across script chunks.
    split = len(payload) // 2
    return ''.join('<script>self.__next_f.push(' + json.dumps([1, chunk]) + ')</script>'
                   for chunk in (payload[:split], payload[split:]))


def article(**changes):
    post = {'title': 'Música & noticias', 'slug': 'musica-noticias',
            'date': '2026-11-28T14:00:00', 'excerpt': '<p>Edición especial</p>',
            'featuredImage': {'node': {'sourceUrl': 'https://example.com/photo.jpg?a=1&b=2'}}}
    post.update(changes)
    return post


class BrandFeedTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.register_blueprint(feeds.mia_bp)

    def test_chunks_unicode_dedup_order_and_timezone(self):
        posts = feeds._posts_from_public_html(html_for([
            article(), article(), article(slug='latest', date='2026-11-29T14:00:00'),
            article(slug='bad', date='not-a-date'), article(slug='future', date='2999-01-01T00:00:00')]))
        self.assertEqual([p['slug'] for p in posts], ['latest', 'musica-noticias'])
        self.assertEqual(posts[0]['date_gmt'], '2026-11-29T20:00:00')
        self.assertEqual(posts[1]['title']['rendered'], 'Música & noticias')

    def test_aware_dates_are_not_shifted_twice(self):
        posts = feeds._posts_from_public_html(html_for([article(date='2026-11-28T20:00:00Z')]))
        self.assertEqual(posts[0]['date_gmt'], '2026-11-28T20:00:00')

    def test_three_routes_work_when_cms_is_unreachable(self):
        response = Mock(text=html_for([article()]))
        with patch.object(feeds.requests, 'get', return_value=response), \
             patch.object(feeds, '_get_sg_session', side_effect=requests.ConnectionError('CMS unavailable')) as cms:
            for brand in ('mia', 'globo', 'clasica'):
                first = self.app.test_client().get('/' + brand + '/rss-proxy')
                second = self.app.test_client().get('/' + brand + '/rss-proxy')
                self.assertEqual(first.status_code, 200)
                root = ET.fromstring(first.data)
                item = root.find('./channel/item')
                link = feeds.BRANDS[brand]['public_base'] + '/musica-noticias'
                self.assertEqual(item.findtext('guid'), link)
                self.assertEqual(item.findtext('link'), link)
                self.assertEqual(item.findtext('title'), 'Música & noticias')
                self.assertEqual(item.findtext('pubDate'), 'Sat, 28 Nov 2026 20:00:00 +0000')
                self.assertEqual(item.find('{http://search.yahoo.com/mrss/}content').get('url'),
                                 'https://example.com/photo.jpg?a=1&b=2')
                self.assertEqual(item.findtext('guid'), ET.fromstring(second.data).findtext('./channel/item/guid'))
            cms.assert_not_called()

    def test_invalid_public_html_falls_back_to_wordpress(self):
        response = Mock(text='<html>No article data</html>')
        session = Mock()
        session.get.return_value.json.return_value = [{'slug': 'wp-article'}]
        with self.app.app_context(), patch.object(feeds.requests, 'get', return_value=response), \
             patch.object(feeds, '_get_sg_session', return_value=session):
            self.assertEqual(feeds._fetch_brand_posts('mia'), [{'slug': 'wp-article'}])

    def test_both_sources_failing_returns_error_not_empty_feed(self):
        with patch.object(feeds.requests, 'get', side_effect=requests.Timeout('public unavailable')), \
             patch.object(feeds, '_get_sg_session', side_effect=requests.ConnectionError('CMS unavailable')):
            self.assertEqual(self.app.test_client().get('/mia/rss-proxy').status_code, 502)

    def test_949_keeps_existing_source(self):
        session = Mock()
        session.get.return_value.json.return_value = [{'slug': 'existing'}]
        with self.app.app_context(), patch.object(feeds.requests, 'get') as public, \
             patch.object(feeds, '_get_sg_session', return_value=session):
            self.assertEqual(feeds._fetch_brand_posts('949'), [{'slug': 'existing'}])
            public.assert_not_called()


if __name__ == '__main__':
    unittest.main()
