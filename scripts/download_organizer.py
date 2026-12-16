"""Choose an evidenced programme date and reserve stable download folders.

Text dates require a complete year, month and day. Numeric dates with the year
last use D/M/YYYY, as specified by this workflow; two-digit years are not guessed.
An OS file lock serializes reservations and is released even if a process exits.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
import errno
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
import unicodedata


_THAI_MONTHS = (
    ('มกราคม', 'ม.ค.'), ('กุมภาพันธ์', 'ก.พ.'), ('มีนาคม', 'มี.ค.'),
    ('เมษายน', 'เม.ย.'), ('พฤษภาคม', 'พ.ค.'), ('มิถุนายน', 'มิ.ย.'),
    ('กรกฎาคม', 'ก.ค.'), ('สิงหาคม', 'ส.ค.'), ('กันยายน', 'ก.ย.'),
    ('ตุลาคม', 'ต.ค.'), ('พฤศจิกายน', 'พ.ย.'), ('ธันวาคม', 'ธ.ค.'),
)
_ENGLISH_MONTHS = (
    ('january', 'jan'), ('february', 'feb'), ('march', 'mar'),
    ('april', 'apr'), ('may',), ('june', 'jun'), ('july', 'jul'),
    ('august', 'aug'), ('september', 'sept', 'sep'), ('october', 'oct'),
    ('november', 'nov'), ('december', 'dec'),
)
_MONTH_NUMBERS = {
    re.sub(r'[.\s]', '', alias): number
    for names in (_THAI_MONTHS, _ENGLISH_MONTHS)
    for number, aliases in enumerate(names, 1) for alias in aliases
}
_MONTH_NAMES = []
for _aliases in (*_THAI_MONTHS, *_ENGLISH_MONTHS):
    for _alias in _aliases:
        if '.' in _alias:
            _MONTH_NAMES.append(r'\.?\s*'.join(map(re.escape, _alias.rstrip('.').split('.'))) + r'\.?')
        else:
            _MONTH_NAMES.append(re.escape(_alias) + (r'\.?' if _alias.isascii() else ''))
_MONTH = '(?:' + '|'.join(sorted(_MONTH_NAMES, key=len, reverse=True)) + ')'
_ERA = r'(?:(?:พ\.?\s*ศ\.?|พุทธศักราช|B\.?E\.?)\s*)?'
_PATTERNS = [
    re.compile(r'(?<!\d)(?P<year>\d{4})[-/.](?P<month>\d{1,2})[-/.](?P<day>\d{1,2})(?!\d)'),
    re.compile(r'(?<!\d)(?P<year>\d{4})\s*年\s*(?P<month>\d{1,2})\s*月\s*(?P<day>\d{1,2})\s*[日号號]?(?!\d)'),
    re.compile(r'(?<!\d)(?P<day>\d{1,2})(?:st|nd|rd|th)?\s+(?P<month_name>' + _MONTH + r')\s*,?\s*' + _ERA + r'(?P<year>\d{4})(?!\d)', re.I),
    re.compile(r'(?<!\w)(?P<month_name>' + _MONTH + r')\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?\s*,?\s*' + _ERA + r'(?P<year>\d{4})(?!\d)', re.I),
    re.compile(r'(?<!\d)(?P<day>\d{1,2})[/.\-](?P<month>\d{1,2})[/.\-](?P<year>\d{4})(?!\d)'),
]
_BROADCAST = re.compile(
    r'播出|首播|播送|放送|播映|ออกอากาศ|ออนแอร์|'
    r'\b(?:air\s*date|first\s+aired|aired|broadcast(?:ing)?|'
    r'premier(?:e[sd]?|ing)|telecast|episode\s+date)\b', re.I)
_ADVERTISING = re.compile(
    r'活动|活動|抽奖|抽獎|售票|优惠|優惠|截止|โฆษณา|กิจกรรม|คอนเสิร์ต|'
    r'จำหน่าย|บัตร|โปรโมชั่น|\b(?:events?|concerts?|tickets?|sales?|promotions?|deadlines?|fan[-\s]*meet(?:ing)?s?)\b', re.I)
_CLAUSE_BOUNDARY = re.compile(r'[\r\n。！？；;!?|，,]|\.(?=\s|$)')
_RANGE_BEFORE = re.compile(r'(?<!\d)\d{1,2}(?:\s+' + _MONTH + r')?\s*[-–—~～/至到]\s*$', re.I)
_RANGE_AFTER = re.compile(r'^\s*[-–—~～/至到]\s*\d{1,2}(?![\d:])')
FINISHED_PREFIX = 'finished '
_FOLDER_NAME = re.compile(r'(?P<date>\d{4}-\d{2}-\d{2}|节目日期未知)_(?P<sequence>\d+)(?: .+)?')
_FOLDER_NAME_MAX_BYTES = 120
# Also neutralize dollar-sign variable expansion when yt-dlp handles the path.
_TITLE_TRANSLATION = str.maketrans('/\\:*?"<>|$', '／＼：＊？＂＜＞｜＄')


def _normalise_digits(text):
    return ''.join(str(unicodedata.decimal(char)) if char.isdecimal() else char for char in text)


def _valid_date(year, month, day):
    year = int(year)
    if 2400 <= year <= 2799:
        year -= 543
    if not 1900 <= year <= 2199:
        raise ValueError('year outside supported programme date range')
    return date(year, int(month), int(day)).isoformat()


def _text_dates(value, field):
    text = _normalise_digits(value)
    found, spans = [], []
    for pattern in _PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(start < other_end and end > other_start for other_start, other_end in spans):
                continue
            spans.append((start, end))
            parts = match.groupdict()
            month = parts.get('month') or _MONTH_NUMBERS.get(re.sub(r'[.\s]', '', parts['month_name'].lower()))
            try:
                parsed = _valid_date(parts['year'], month, parts['day'])
            except (ValueError, TypeError):
                continue
            found.append({'date': parsed, 'field': field, 'text': value[start:end],
                          '_start': start, '_end': end})
            if (_RANGE_BEFORE.search(text[max(0, start - 40):start])
                    or _RANGE_AFTER.search(text[end:end + 20])):
                found[-1]['ambiguity'] = 'date_range'
                found[-1]['context'] = value[max(0, start - 40):end + 40].strip()
    return sorted(found, key=lambda item: item['_start'])


def _description_context(value, candidate):
    start, end = candidate['_start'], candidate['_end']
    left = _CLAUSE_BOUNDARY.split(value[max(0, start - 90):start])[-1]
    right = _CLAUSE_BOUNDARY.split(value[end:end + 55])[0]
    context = left + candidate['text'] + right
    date_start, date_end = len(left), len(left) + len(candidate['text'])

    def distance(match):
        return max(date_start - match.end(), match.start() - date_end, 0)

    broadcast = [distance(match) for match in _BROADCAST.finditer(context)]
    advertising = [distance(match) for match in _ADVERTISING.finditer(context)]
    if not broadcast or min(broadcast) > 70:
        return None
    if advertising and min(advertising) <= min(broadcast):
        return None
    return context.strip()


def _title_date_allowed(value, candidate, candidates):
    """An unlabelled title date is useful, but an explicitly advertised date is not."""
    index = candidates.index(candidate)
    previous_end = candidates[index - 1]['_end'] if index else 0
    next_start = candidates[index + 1]['_start'] if index + 1 < len(candidates) else len(value)
    left = _CLAUSE_BOUNDARY.split(value[max(previous_end, candidate['_start'] - 90):candidate['_start']])[-1]
    following = value[candidate['_end']:next_start]
    # In "2026-11-20 抽奖截止 2026-12-01", the words between dates label
    # the following date. A clause boundary makes a trailing label local again.
    right = (_CLAUSE_BOUNDARY.split(following)[0]
             if index + 1 == len(candidates) or _CLAUSE_BOUNDARY.search(following) else '')
    context = left + candidate['text'] + right
    date_start, date_end = len(left), len(left) + len(candidate['text'])

    def distance(match):
        return max(date_start - match.end(), match.start() - date_end, 0)

    advertising = [distance(match) for match in _ADVERTISING.finditer(context)]
    if not advertising:
        return True
    broadcast = [distance(match) for match in _BROADCAST.finditer(context)]
    return bool(broadcast) and min(broadcast) < min(advertising)


def _metadata_date(value):
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r'(\d{4})-?(\d{2})-?(\d{2})', value.strip())
    if not match:
        return None
    try:
        return _valid_date(*match.groups())
    except ValueError:
        return None


def choose_programme_date(info):
    """Return an ISO date, its source and evidence; never use the download day.

    A disagreement among text dates falls back to platform date metadata while
    preserving the conflicting candidates. No upload date is used to decide
    which of two conflicting programme dates is correct.
    """
    candidates = []
    for field in ('title', 'description'):
        value = info.get(field)
        if not isinstance(value, str):
            continue
        field_candidates = _text_dates(value, field)
        for candidate in field_candidates:
            if field == 'title' and not _title_date_allowed(value, candidate, field_candidates):
                continue
            if field == 'description':
                context = _description_context(value, candidate)
                if context is None:
                    continue
                candidate['context'] = context
            candidates.append({key: item for key, item in candidate.items() if not key.startswith('_')})
    dates = sorted({item['date'] for item in candidates})
    has_range = any(item.get('ambiguity') == 'date_range' for item in candidates)
    conflicts = dates if len(dates) > 1 or has_range else []
    if len(dates) == 1 and not has_range:
        return {'date': dates[0], 'source': candidates[0]['field'],
                'evidence': candidates, 'conflicts': []}
    for field in ('release_date', 'upload_date'):
        parsed = _metadata_date(info.get(field))
        if parsed:
            return {'date': parsed, 'source': field,
                    'evidence': [{'date': parsed, 'field': field, 'text': info[field]}],
                    'conflicts': conflicts, 'ambiguous_candidates': candidates}
    return {'date': None, 'source': 'unknown', 'evidence': candidates,
            'conflicts': conflicts, 'reason': ('date_range' if has_range else
                                              'conflicting_text_dates' if conflicts else 'no_valid_date')}


@contextmanager
def _reservation_lock(root, timeout=30):
    """Keep the lock file: unlinking it can let two processes lock different files."""
    lock = (root / '.download-organizer.lock').open('a+b')
    acquired = False
    try:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0:
                lock.write(b'\0')
                lock.flush()
        else:
            import fcntl
        deadline = time.monotonic() + timeout
        while True:
            try:
                lock.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError('Timed out waiting for download folder reservation') from error
                time.sleep(0.05)
        yield
    finally:
        if acquired:
            lock.seek(0)
            if os.name == 'nt':
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


def _identity(info):
    identifier = info.get('id')
    extractor = info.get('extractor_key') or info.get('extractor')
    if identifier is None or not str(identifier).strip() or not isinstance(extractor, str) or not extractor.strip():
        raise ValueError('A video id and extractor are required to reserve a download folder')
    return str(identifier), extractor.strip().casefold()


def publish_file_if_absent(source, target):
    """Atomically publish a complete file without replacing an existing target.

    Cooperating publishers share the directory's OS lock. A dangling symlink or
    any other existing directory entry also counts as an occupied target name.
    The source and unrelated files are never modified or removed.
    """
    source, target = Path(source), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('wb', prefix=f'.{target.name}.', suffix='.tmp',
                                         dir=target.parent, delete=False) as output:
            temporary = Path(output.name)
            with source.open('rb') as incoming:
                shutil.copyfileobj(incoming, output, length=1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        with _reservation_lock(target.parent):
            if os.path.lexists(target):
                return False
            os.replace(temporary, target)
            return True
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def _write_reservation(path, document):
    # A complete JSON appears atomically. A crash leaves only an empty reserved
    # directory or an inspectable temporary file; no existing file is removed.
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', newline='\n',
                                     prefix='.download-', suffix='.tmp', dir=path, delete=False) as handle:
        json.dump(document, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
        handle.flush()
        os.fsync(handle.fileno())
        temporary = Path(handle.name)
    temporary.replace(path / '.download.json')


def format_destination_name(date_label, sequence_label, title):
    prefix = f'{date_label}_{sequence_label}'
    if not isinstance(title, str):
        return prefix
    title = re.sub(r'[\x00-\x1f\x7f]', ' ', title).translate(_TITLE_TRANSLATION)
    title = ' '.join(title.split())
    # Leave room for the date and sequence, and cut only at UTF-8 character boundaries.
    limit = _FOLDER_NAME_MAX_BYTES - len(prefix.encode('utf-8')) - 1
    title = title.encode('utf-8')[:limit].decode('utf-8', errors='ignore').rstrip(' .')
    return f'{prefix} {title}' if title else prefix


def reserve_destination(root, info, date_info=None):
    """Reserve a dated, numbered folder with the original video title.

    Existing non-empty or unrecognized folders are never claimed. Reservations
    survive retries, title changes, and later improvements to date metadata.
    """
    identifier, extractor = _identity(info)
    date_info = choose_programme_date(info) if date_info is None else date_info
    programme_date = date_info.get('date')
    if programme_date is not None:
        if not isinstance(programme_date, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', programme_date):
            raise ValueError('Programme date must be an ISO date or None')
        date.fromisoformat(programme_date)
    prefix = programme_date or '节目日期未知'
    root = Path(root).expanduser().absolute()
    root.mkdir(parents=True, exist_ok=True)
    with _reservation_lock(root):
        sequence = 1
        for folder in sorted(root.iterdir()):
            match = _FOLDER_NAME.fullmatch(folder.name.removeprefix(FINISHED_PREFIX))
            if not match:
                continue
            # Files and folders in both naming formats retain their sequence numbers.
            if match['date'] == prefix:
                sequence = max(sequence, int(match['sequence']) + 1)
            if folder.is_symlink() or not folder.is_dir():
                continue
            try:
                saved = json.loads((folder / '.download.json').read_text(encoding='utf-8'))
                if _identity(saved) == (identifier, extractor):
                    return folder
            except (OSError, ValueError, TypeError, AttributeError, UnicodeError):
                continue
        while True:
            destination = root / format_destination_name(prefix, f'{sequence:02d}', info.get('title'))
            try:
                destination.mkdir()
                break
            except FileExistsError:
                sequence += 1
        document = {
            'schema_version': 1, 'id': identifier,
            'extractor': info.get('extractor'), 'extractor_key': info.get('extractor_key') or info.get('extractor'),
            'title': info.get('title'), 'basename': destination.name,
            'programme_date': programme_date, 'date_source': date_info.get('source', 'unknown'),
            'date_evidence': date_info.get('evidence', []), 'date_resolution': date_info,
            'reserved_at': datetime.now(timezone.utc).isoformat(),
        }
        _write_reservation(destination, document)
        return destination
