"""Owner identity and coordinate protection in the real map page processor."""
import unittest
from unittest.mock import Mock, patch

from crawling import cache_api
from crawling.cache_crawler import CacheCrawler
from crawling.cache_parser import process_cache_item


class OwnerGuidRegression(unittest.TestCase):
    def setUp(self):
        self.lookup = self.enterContext(patch.object(cache_api, "_extract_owner_guid_from_detail_page",
                                                     return_value=None))

    def test_metadata_change_preserves_guid_for_same_owner(self):
        existing = {"owner_username": "Alice", "owner_guid": "guid-old"}
        latest = {"owner_username": "Alice", "owner_guid": None, "premium_only": False}
        self.assertEqual(cache_api._resolve_owner_guid(existing, latest, "GC1"), "guid-old")
        self.lookup.assert_not_called()

    def test_transfer_uses_new_guid_when_lookup_succeeds(self):
        self.lookup.return_value = "guid-new"
        self.assertEqual(cache_api._resolve_owner_guid(
            {"owner_username": "Alice", "owner_guid": "guid-old"},
            {"owner_username": "Bob", "premium_only": True}, "GC1"), "guid-new")
        self.lookup.assert_called_once_with("GC1", True)

    def test_transfer_clears_old_guid_when_lookup_fails(self):
        self.assertIsNone(cache_api._resolve_owner_guid(
            {"owner_username": "Alice", "owner_guid": "guid-old"},
            {"owner_username": "Bob", "premium_only": False}, "GC1"))

    def test_missing_guid_stays_missing_for_same_owner(self):
        self.assertIsNone(cache_api._resolve_owner_guid(
            {"owner_username": "Alice", "owner_guid": None},
            {"owner_username": "Alice", "premium_only": False}, "GC1"))
        self.lookup.assert_not_called()

    def test_page_transfer_keeps_premium_coordinates_and_drops_stale_identity(self):
        crawler = CacheCrawler(Mock(), Mock())
        item = dict(code="GC1", country="China", premiumOnly=True, owner={"username": "Bob"})
        earlier = process_cache_item(item)
        earlier.update(latitude=30, longitude=120, owner_username="Alice", owner_guid="guid-old")
        crawler.records["GC1"] = earlier
        changes, added = crawler.collect_changes([item, item], (40, 110, 20, 125))
        self.assertEqual((len(changes), added), (1, 0))
        self.assertEqual((changes[0]["latitude"], changes[0]["longitude"]), (30, 120))
        self.assertIsNone(changes[0]["owner_guid"])
        self.lookup.assert_called_once_with("GC1", True)


if __name__ == "__main__":
    unittest.main()
