"""Offline programme-date and cross-process folder reservation checks."""
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import download_organizer as organizer


def _reserve_in_process(payload):
    root, identifier = payload
    return str(organizer.reserve_destination(root, {'id': identifier, 'extractor_key': 'Youtube',
                                                   'title': 'Episode 2026-11-26'}))


def _publish_in_process(source, target, ready, start, results):
    ready.put(True)
    if not start.wait(10):
        raise TimeoutError('Publication test did not start')
    results.put((source, organizer.publish_file_if_absent(source, target)))


class ProgrammeDateTests(unittest.TestCase):
    def test_title_precedes_upload_and_release(self):
        result = organizer.choose_programme_date({'title': '节目 EP.12 2026-11-26',
                                                 'release_date': '20261127', 'upload_date': '20261128'})
        self.assertEqual((result['date'], result['source']), ('2026-11-26', 'title'))

    def test_real_world_date_formats_and_buddhist_years(self):
        for title in ('2026-11-26', '2026/11/26', '2026.11.26', '2026年11月26日',
                      '26 November 2026', '26 Nov. 2026', 'November 26, 2026',
                      '26th November 2026', '26/11/2026', '26.11.2026',
                      '26 พฤศจิกายน 2569', '26 พ.ย. 2569', '๒๖ พ.ย. พ.ศ.๒๕๖๙'):
            with self.subTest(title=title):
                self.assertEqual(organizer.choose_programme_date({'title': title})['date'], '2026-11-26')

    def test_thai_months_are_not_confused(self):
        for month, name in enumerate(('ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.',
                                      'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.'), 1):
            with self.subTest(month=month):
                result = organizer.choose_programme_date({'description': f'ออกอากาศ 15 {name} 2569'})
                self.assertEqual(result['date'], f'2026-{month:02d}-15')
                self.assertEqual(result['source'], 'description')

    def test_description_requires_local_broadcast_context(self):
        descriptions = ('Fan meeting: 26 Nov 2026', '活动日期 2026年11月26日',
                        'ออกอากาศทุกวันเสาร์\nโปรโมชั่นถึง 26 พฤศจิกายน 2569',
                        'Broadcast every week. Tickets for concert 26 Nov 2026',
                        '播出时间每周六，活动截止 2026-11-26')
        for description in descriptions:
            with self.subTest(description=description):
                result = organizer.choose_programme_date({'description': description, 'upload_date': '20261127'})
                self.assertEqual((result['date'], result['source']), ('2026-11-27', 'upload_date'))

    def test_description_accepts_broadcast_in_different_languages(self):
        for description in ('First aired: 26 Nov 2026', '播出日期：2026年11月26日',
                            '2026-11-26 首播', 'ออกอากาศ 26 พฤศจิกายน 2569',
                            'Premieres November 26, 2026'):
            with self.subTest(description=description):
                self.assertEqual(organizer.choose_programme_date({'description': description})['date'], '2026-11-26')

    def test_same_sentence_ticket_date_does_not_conflict_with_air_date(self):
        result = organizer.choose_programme_date({
            'description': 'Broadcast 2026-11-20, tickets available 2026-11-25', 'upload_date': '20261121'})
        self.assertEqual((result['date'], result['source']), ('2026-11-20', 'description'))

    def test_filming_date_and_air_date_are_separate_clauses(self):
        result = organizer.choose_programme_date({
            'description': 'Filmed 2026-11-20, first aired 2026-11-26', 'upload_date': '20261127'})
        self.assertEqual((result['date'], result['source']), ('2026-11-26', 'description'))

    def test_title_advertising_dates_are_not_programme_dates(self):
        for title in ('EP12 抽奖截止2026-12-01', 'EP12 活动日期2026-12-01',
                      'EP12 售票2026-12-01', 'EP12 2026-12-01 抽奖截止',
                      'Concert tickets available 1 December 2026'):
            with self.subTest(title=title):
                result = organizer.choose_programme_date({'title': title, 'upload_date': '20261126'})
                self.assertEqual((result['date'], result['source']), ('2026-11-26', 'upload_date'))

    def test_title_programme_and_advertising_dates_are_separated(self):
        for title in ('EP12 2026-11-26 抽奖截止2026-12-01',
                      '首播2026-11-26，售票2026-12-01',
                      '抽奖截止2026-12-01 | EP12 2026-11-26',
                      '2026-11-26 首播，2026-12-01 抽奖截止'):
            with self.subTest(title=title):
                result = organizer.choose_programme_date({'title': title, 'upload_date': '20261127'})
                self.assertEqual((result['date'], result['source']), ('2026-11-26', 'title'))

    def test_abbreviated_date_ranges_do_not_choose_one_endpoint(self):
        for title in ('26-27 November 2026', '26 Nov - 1 Dec 2026',
                      '2026年11月25-26日合集', '2026-11-25至26 合集'):
            with self.subTest(title=title):
                result = organizer.choose_programme_date({'title': title, 'upload_date': '20261128'})
                self.assertEqual((result['date'], result['source']), ('2026-11-28', 'upload_date'))
                self.assertTrue(result['conflicts'])

    def test_multi_date_conflicts_are_preserved_without_choosing_one(self):
        result = organizer.choose_programme_date({'title': '2026-11-25 / 2026-11-26 合集',
                                                 'upload_date': '20261127'})
        self.assertEqual((result['date'], result['source']), ('2026-11-27', 'upload_date'))
        self.assertEqual(result['conflicts'], ['2026-11-25', '2026-11-26'])
        self.assertEqual(len(result['ambiguous_candidates']), 2)

    def test_title_description_conflict_is_not_resolved_by_upload_agreement(self):
        result = organizer.choose_programme_date({'title': '2026-11-25',
                                                 'description': '播出日期 2026-11-26', 'upload_date': '20261125'})
        self.assertEqual(result['source'], 'upload_date')
        self.assertEqual(result['conflicts'], ['2026-11-25', '2026-11-26'])

    def test_repeated_same_date_is_not_a_conflict(self):
        result = organizer.choose_programme_date({'title': '2026-11-26', 'description': '播出日期 26 Nov 2026'})
        self.assertEqual((result['date'], result['source'], result['conflicts']), ('2026-11-26', 'title', []))
        self.assertEqual(len(result['evidence']), 2)

    def test_invalid_dates_do_not_roll_over_or_use_download_day(self):
        for title in ('2026-02-29', '31/11/2026', '26 พ.ย. 69', 'Episode 261126', '2026-13-01'):
            with self.subTest(title=title):
                result = organizer.choose_programme_date({'title': title, 'timestamp': 1795651200})
                self.assertIsNone(result['date'])
                self.assertEqual(result['source'], 'unknown')
        self.assertEqual(organizer.choose_programme_date({'title': '2024年2月29日'})['date'], '2024-02-29')

    def test_platform_precedence_and_validation(self):
        self.assertEqual(organizer.choose_programme_date({'release_date': '20261125', 'upload_date': '20261126'})['source'], 'release_date')
        result = organizer.choose_programme_date({'release_date': '20260230', 'upload_date': '2026-11-26'})
        self.assertEqual((result['date'], result['source']), ('2026-11-26', 'upload_date'))
        self.assertIsNone(organizer.choose_programme_date({'upload_date': 'not a date'})['date'])


class ReservationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='organizer-中文-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def info(self, identifier='one', title='Episode 2026-11-26'):
        return {'id': identifier, 'extractor_key': 'Youtube', 'title': title}

    def test_order_same_day_and_metadata_preserve_original_identity(self):
        first = organizer.reserve_destination(self.root, self.info('one'))
        second = organizer.reserve_destination(self.root, self.info('two', 'รายการ 2026-11-26'))
        self.assertEqual(first.name, '2026-11-26_01 Episode 2026-11-26')
        self.assertEqual(second.name, '2026-11-26_02 รายการ 2026-11-26')
        saved = json.loads((first / '.download.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['title'], 'Episode 2026-11-26')
        self.assertEqual(saved['extractor_key'], 'Youtube')
        self.assertEqual(saved['date_source'], 'title')
        self.assertEqual(saved['basename'], first.name)

    def test_retry_reuses_original_folder_after_title_and_date_change(self):
        first = organizer.reserve_destination(self.root, self.info(title='No date'))
        media = first / 'original.part'
        media.write_bytes(b'keep downloaded bytes')
        marker = (first / '.download.json').read_bytes()
        second = organizer.reserve_destination(self.root, self.info(title='Updated 2026-11-26'))
        self.assertEqual(second, first)
        self.assertEqual(first.name, '节目日期未知_01 No date')
        self.assertEqual(media.read_bytes(), b'keep downloaded bytes')
        self.assertEqual((first / '.download.json').read_bytes(), marker)

    def test_same_id_on_different_extractors_is_not_same_video(self):
        first = organizer.reserve_destination(self.root, self.info())
        second = organizer.reserve_destination(self.root, {**self.info(), 'extractor_key': 'Vimeo'})
        self.assertNotEqual(first, second)

    def test_finished_folder_keeps_its_reservation_and_sequence(self):
        first = organizer.reserve_destination(self.root, self.info())
        marker = (first / '.download.json').read_bytes()
        finished = first.rename(first.with_name('finished ' + first.name))

        self.assertEqual(organizer.reserve_destination(self.root, self.info(title='Updated')), finished)
        self.assertEqual((finished / '.download.json').read_bytes(), marker)
        self.assertEqual(organizer.reserve_destination(self.root, self.info('two')).name,
                         '2026-11-26_02 Episode 2026-11-26')

    def test_existing_unknown_or_damaged_folders_are_preserved(self):
        existing = self.root / '2026-11-26_01'
        existing.mkdir()
        (existing / '.download.json').write_text('user file / invalid json', encoding='utf-8')
        destination = organizer.reserve_destination(self.root, self.info())
        self.assertEqual(destination.name, '2026-11-26_02 Episode 2026-11-26')
        self.assertEqual((existing / '.download.json').read_text(encoding='utf-8'), 'user file / invalid json')

    def test_sequence_does_not_reuse_gaps_before_later_allocations(self):
        (self.root / '2026-11-26_03 Previous episode').mkdir()
        self.assertEqual(organizer.reserve_destination(self.root, self.info()).name,
                         '2026-11-26_04 Episode 2026-11-26')

    def test_legacy_date_only_folder_is_reused(self):
        existing = self.root / '2026-11-26_01'
        existing.mkdir()
        marker = existing / '.download.json'
        original = json.dumps({**self.info(), 'basename': existing.name, 'schema_version': 1})
        marker.write_text(original, encoding='utf-8')
        self.assertEqual(organizer.reserve_destination(self.root, self.info(title='New title')), existing)
        self.assertEqual(marker.read_text(encoding='utf-8'), original)

    def test_title_is_safe_and_shortened_without_losing_original_metadata(self):
        title = 'รายการ | 100%\n你:好/🙂' + 'ไทย🙂' * 40
        folder = organizer.reserve_destination(self.root, {**self.info(title=title), 'upload_date': '20261126'})
        self.assertTrue(folder.name.startswith('2026-11-26_01 รายการ ｜ 100% 你：好／🙂'))
        self.assertLessEqual(len(folder.name.encode('utf-8')), 120)
        self.assertNotIn('\ufffd', folder.name)
        self.assertEqual(json.loads((folder / '.download.json').read_text(encoding='utf-8'))['title'], title)

    def test_missing_title_uses_only_date_and_sequence(self):
        folder = organizer.reserve_destination(self.root, self.info(title=None))
        self.assertEqual(folder.name, '节目日期未知_01')

    def test_missing_identity_and_unsafe_dates_fail_without_reserving(self):
        with self.assertRaises(ValueError):
            organizer.reserve_destination(self.root, {'title': 'No id'})
        with self.assertRaises(ValueError):
            organizer.reserve_destination(self.root, self.info(), {'date': '../escape'})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_concurrent_processes_allocate_distinct_and_shared_videos_safely(self):
        context = multiprocessing.get_context('spawn')
        identifiers = ['same'] * 4 + ['two', 'three', 'four', 'five']
        with context.Pool(4) as pool:
            paths = pool.map(_reserve_in_process, [(str(self.root), item) for item in identifiers])
        self.assertEqual(len(set(paths[:4])), 1)
        self.assertEqual(len(set(paths)), 5)
        self.assertEqual(sorted(Path(item).name for item in set(paths)),
                         [f'2026-11-26_{number:02d} Episode 2026-11-26' for number in range(1, 6)])

    def test_process_exit_releases_lock_without_deleting_lock_file(self):
        script = (
            'import os,sys; from pathlib import Path; '
            f'sys.path.insert(0,{str(Path(organizer.__file__).parent)!r}); '
            'import download_organizer as d; '
            f'lock=d._reservation_lock(Path({str(self.root)!r})); '
            'lock.__enter__(); os._exit(0)')
        subprocess.run([sys.executable, '-c', script], check=True, timeout=10)
        self.assertTrue((self.root / '.download-organizer.lock').exists())
        self.assertEqual(organizer.reserve_destination(self.root, self.info()).name,
                         '2026-11-26_01 Episode 2026-11-26')


class FilePublicationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='publisher-中文-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / 'downloaded.jpg'
        self.source.write_bytes(b'complete-cover-content' * 10000)
        self.target = self.root / 'output' / 'cover.jpg'

    def assert_no_publish_temporaries(self):
        self.assertEqual(list(self.target.parent.glob('.cover.jpg.*.tmp')), [])

    def test_complete_publication_and_existing_file_are_preserved(self):
        original = self.source.read_bytes()
        self.assertTrue(organizer.publish_file_if_absent(self.source, self.target))
        self.assertEqual(self.target.read_bytes(), original)
        self.source.write_bytes(b'replacement must not win')
        self.assertFalse(organizer.publish_file_if_absent(self.source, self.target))
        self.assertEqual(self.target.read_bytes(), original)
        self.assertEqual(self.source.read_bytes(), b'replacement must not win')
        self.assert_no_publish_temporaries()

    def test_dangling_symlink_is_an_occupied_target(self):
        self.target.parent.mkdir()
        missing = self.root / 'missing-original.jpg'
        try:
            self.target.symlink_to(missing)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f'This host cannot create symlinks: {error}')
        link_target = os.readlink(self.target)
        self.assertFalse(self.target.exists())
        self.assertFalse(organizer.publish_file_if_absent(self.source, self.target))
        self.assertTrue(self.target.is_symlink())
        self.assertEqual(os.readlink(self.target), link_target)
        self.assertFalse(missing.exists())
        self.assert_no_publish_temporaries()

    def test_copy_failure_leaves_no_partial_target_or_own_temporary(self):
        def interrupted_copy(incoming, output, length):
            output.write(incoming.read(5))
            raise OSError('copy interrupted')

        self.target.parent.mkdir()
        unrelated = self.target.parent / '.cover.jpg.user.tmp'
        unrelated.write_bytes(b'user file')
        with patch.object(organizer.shutil, 'copyfileobj', side_effect=interrupted_copy):
            with self.assertRaisesRegex(OSError, 'copy interrupted'):
                organizer.publish_file_if_absent(self.source, self.target)
        self.assertFalse(os.path.lexists(self.target))
        self.assertEqual(unrelated.read_bytes(), b'user file')
        self.assertEqual(list(self.target.parent.glob('.cover.jpg.*.tmp')), [unrelated])

    def test_publish_failure_leaves_no_partial_target_or_temporary(self):
        with patch.object(organizer.os, 'replace', side_effect=OSError('publish failed')):
            with self.assertRaisesRegex(OSError, 'publish failed'):
                organizer.publish_file_if_absent(self.source, self.target)
        self.assertFalse(os.path.lexists(self.target))
        self.assert_no_publish_temporaries()

    def test_two_processes_publish_exactly_one_complete_file(self):
        other = self.root / 'other.jpg'
        other.write_bytes(b'alternate-complete-image' * 10000)
        context = multiprocessing.get_context('spawn')
        ready, results, start = context.Queue(), context.Queue(), context.Event()
        processes = [context.Process(target=_publish_in_process,
                                     args=(str(source), str(self.target), ready, start, results))
                     for source in (self.source, other)]
        try:
            for process in processes:
                process.start()
            for _ in processes:
                ready.get(timeout=10)
            start.set()
            outcomes = [results.get(timeout=10) for _ in processes]
            winners = [source for source, published in outcomes if published]
            self.assertEqual(len(winners), 1)
            self.assertEqual(self.target.read_bytes(), Path(winners[0]).read_bytes())
            self.assert_no_publish_temporaries()
        finally:
            start.set()
            for process in processes:
                process.join(timeout=5)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=5)
            ready.close()
            results.close()


if __name__ == '__main__':
    unittest.main()
