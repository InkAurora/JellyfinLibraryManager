"""
Episode naming helpers for the Jellyfin Library Manager.

Jellyfin guesses episode numbers from file names. Release names such as
"Cyberpunk Edgerunners 2 - 01" make it pick the number in the show title,
so library links get a clean "Show S01E01.mkv" name when the episode number
is certain, and keep the release name when it is not. Half episodes such as
"10.5" are specials, so they get a Season 00 name.
"""

import os
import re
from collections import Counter
from typing import Dict, List, Optional, Tuple, Union
from config import VIDEO_EXTENSIONS

EXTRAS_FOLDER_NAME = "extras"

# An episode number is an int, or a float for half episodes such as 10.5.
EpisodeNumber = Union[int, float]

_EPISODE_DIGITS = r'(\d{1,4}(?:\.\d)?)'
_BRACKETED = re.compile(r'\[[^\]]*\]|\([^)]*\)|\{[^}]*\}')
_SEASON_EPISODE = re.compile(r'(?<![a-z0-9])s(\d{1,2})[ ._-]?e(\d{1,4})(?!\d)', re.IGNORECASE)
_CROSS_EPISODE = re.compile(r'(?<![a-z0-9])(\d{1,2})x(\d{2,3})(?!\d)', re.IGNORECASE)
_TAGGED_EPISODE = re.compile(
    rf'(?<![a-z0-9])(?:episode|ep|e(?=\d))[ ._-]*{_EPISODE_DIGITS}(?:v\d{{1,2}})?(?![a-z0-9]|\.\d)', re.IGNORECASE
)
_DASH_EPISODE = re.compile(rf'(?<= - ){_EPISODE_DIGITS}(?:v\d{{1,2}})?(?![a-z0-9]|\.\d)', re.IGNORECASE)
_NUMBER_TOKEN = re.compile(rf'(?<![a-z0-9]){_EPISODE_DIGITS}(?:v\d{{1,2}})?(?![a-z0-9])', re.IGNORECASE)
_SEASON_WORD = re.compile(
    r'(?<![a-z0-9])(?:season[ ._-]?(\d{1,2})|s(\d{1,2})(?=e\d|[^a-z0-9]|$)|(\d{1,2})(?:st|nd|rd|th)[ ._-]?season)(?!\d)',
    re.IGNORECASE,
)
_SPECIALS_WORD = re.compile(r'(?<![a-z0-9])(?:specials?|ovas?|oads?|sp\d{0,2})(?![a-z0-9])', re.IGNORECASE)

_EXTRA_KEYWORDS = r'(?:nc ?op|nc ?ed|creditless|opening|ending|op|ed|pv|cm|menu|preview|trailer|teaser|promo)'
_EXTRA_AT_START = re.compile(
    r'^(?:(?:nc ?)?(?:op|ed)(?: ?\d{1,2}[a-z]?(?: |$)|$)'
    r'|(?:creditless|opening|ending|pv|cm|menu|preview|trailer|teaser|promo)s?(?: ?\d{1,2})?(?: |$))'
)
_EXTRA_AFTER_DASH = re.compile(rf' - {_EXTRA_KEYWORDS}s?(?: ?\d{{1,2}}[a-z]?)?(?: ?v\d)?$')
_EXTRA_ANYWHERE = re.compile(r'(?<![a-z0-9])(?:nc ?op|nc ?ed|creditless|textless)(?![a-z])')
_EXTRAS_FOLDER = re.compile(
    r'^(?:extras?|bonus(?: features)?|featurettes?|interviews?|trailers?|menus?|previews?|pvs?|cms?|op ?(?:&|and|\+)? ?ed)$'
)


def _clean_stem(file_name: str) -> str:
    """Drop a video extension and bracketed tags, and normalize separators."""
    stem, extension = os.path.splitext(file_name)
    if extension.lower() not in VIDEO_EXTENSIONS:
        stem = file_name
    stem = _BRACKETED.sub(' ', stem).replace('_', ' ')
    return ' '.join(stem.split())


def _words(name: str) -> str:
    """Lowercase words for keyword checks, with dots treated as spaces."""
    return ' '.join(_clean_stem(name).replace('.', ' ').lower().split())


def is_extra_video(file_name: str) -> bool:
    """Return True for openings, endings, previews, menus, and similar extras."""
    words = _words(file_name)
    return bool(
        _EXTRA_AT_START.search(words)
        or _EXTRA_AFTER_DASH.search(words)
        or _EXTRA_ANYWHERE.search(words)
    )


def is_extras_folder(folder_name: str) -> bool:
    """Return True for torrent subfolders that hold extras, not episodes."""
    words = _words(folder_name)
    return bool(_EXTRAS_FOLDER.search(words) or _EXTRA_ANYWHERE.search(words))


def is_specials_name(name: str) -> bool:
    """Return True for folder or file names that mark specials or OVAs."""
    return bool(_SPECIALS_WORD.search(_clean_stem(name)))


def season_number_in_name(name: str) -> Optional[int]:
    """Find an explicit season number such as S02E01, 2x01, Season 2, S2, or 2nd Season."""
    stem = _clean_stem(name)
    for pattern in (_SEASON_EPISODE, _CROSS_EPISODE):
        match = pattern.search(stem)
        if match:
            return int(match.group(1))
    match = _SEASON_WORD.search(stem)
    if match:
        return int(next(group for group in match.groups() if group is not None))
    return None


def _episode_number(text: str) -> EpisodeNumber:
    """Parse "07" as 7 and "10.5" as 10.5."""
    value = float(text)
    return int(value) if value.is_integer() else value


def _explicit_episode(stem: str) -> Optional[EpisodeNumber]:
    for pattern, group in ((_SEASON_EPISODE, 2), (_CROSS_EPISODE, 2), (_TAGGED_EPISODE, 1), (_DASH_EPISODE, 1)):
        match = pattern.search(stem)
        if match:
            return _episode_number(match.group(group))
    return None


def _varying_position(token_lists: List[List[EpisodeNumber]]) -> Optional[int]:
    """Find the first number position that differs between files, if each file has its own value."""
    shortest = min(len(tokens) for tokens in token_lists)
    for position in range(shortest):
        values = {tokens[position] for tokens in token_lists}
        if len(values) == 1:
            continue
        return position if len(values) == len(token_lists) else None
    return None


def detect_episode_numbers(file_names: List[str]) -> Dict[str, Optional[EpisodeNumber]]:
    """Detect episode numbers for files from one source folder. Unknown numbers stay None."""
    stems = {file_name: _clean_stem(file_name) for file_name in file_names}
    numbers = {file_name: _explicit_episode(stem) for file_name, stem in stems.items()}

    pending = [file_name for file_name in file_names if numbers[file_name] is None]
    if len(pending) > 1:
        token_lists = {
            file_name: [_episode_number(token) for token in _NUMBER_TOKEN.findall(stems[file_name])]
            for file_name in pending
        }
        position = _varying_position(list(token_lists.values()))
        if position is not None:
            for file_name in pending:
                numbers[file_name] = token_lists[file_name][position]
    return numbers


def plan_episode_links(sources_by_season: Dict[int, List[str]], show_title: str) -> Dict[str, Tuple[int, str]]:
    """Map each episode source path to its (season number, library link name).

    Half episodes such as "10.5" move to Season 00 and get the next free
    special number. Files with an unknown or shared number keep their release name.
    """
    season_by_path: Dict[str, int] = {}
    episode_by_path: Dict[str, Optional[EpisodeNumber]] = {}
    for season_number, source_paths in sources_by_season.items():
        paths_by_folder: Dict[str, List[str]] = {}
        for source_path in source_paths:
            season_by_path[source_path] = season_number
            paths_by_folder.setdefault(os.path.dirname(source_path), []).append(source_path)
        for folder_paths in paths_by_folder.values():
            numbers = detect_episode_numbers([os.path.basename(path) for path in folder_paths])
            for path in folder_paths:
                episode_by_path[path] = numbers[os.path.basename(path)]

    half_episodes = sorted(
        (path for path, number in episode_by_path.items() if isinstance(number, float)),
        key=lambda path: (season_by_path[path], episode_by_path[path], path),
    )
    used_specials = [
        number for path, number in episode_by_path.items()
        if season_by_path[path] == 0 and isinstance(number, int)
    ]
    next_special = max(used_specials, default=0) + 1
    for path in half_episodes:
        season_by_path[path] = 0
        episode_by_path[path] = next_special
        next_special += 1

    episode_counts = Counter(
        (season_by_path[path], number) for path, number in episode_by_path.items() if number is not None
    )
    show_name = ' '.join(show_title.split())
    plans: Dict[str, Tuple[int, str]] = {}
    for source_path, season_number in season_by_path.items():
        episode = episode_by_path[source_path]
        if episode is None or episode_counts[(season_number, episode)] > 1 or not show_name:
            plans[source_path] = (season_number, os.path.basename(source_path))
            continue
        extension = os.path.splitext(source_path)[1]
        plans[source_path] = (season_number, f"{show_name} S{season_number:02d}E{episode:02d}{extension}")
    return plans
