from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
import re
from typing import Any
import unicodedata

try:  # Parser of the standard re module, used to find literals a regex requires.
    from re import _constants as _re_constants, _parser as _re_parser
except ImportError:  # pragma: no cover - layout of a future Python
    _re_constants = _re_parser = None

MORPH_VERSION = "local-v5-nfkc-whitespace-zero-width-regex-source-offset"
MORPH_REWRITES: tuple[tuple[str, str], ...] = (
    ("않습니다", "않음"),
    ("있으신", "있는"),
    ("하시는", "하는"),
    ("합니다", "함"),
    ("하신", "한"),
    ("이신", "인"),
    ("으신", "은"),
)
# One alternation in MORPH_REWRITES order. ``finditer`` scans left to right,
# tries the alternatives in tuple order at each position and resumes after the
# consumed source. That is the rewrite cursor loop: at a cursor the first
# rewrite (in tuple order) whose source starts there wins; otherwise the
# cursor advances by one character.
_MORPH_SOURCE_PATTERN = re.compile(
    "|".join(re.escape(source) for source, _target in MORPH_REWRITES)
)
_MORPH_TARGETS: dict[str, str] = {}
for _source, _target in MORPH_REWRITES:
    _MORPH_TARGETS.setdefault(_source, _target)
del _source, _target
ZERO_WIDTH = frozenset({"\u200b", "\u200c", "\u200d", "\ufeff"})
_KEPT_CONTROLS = frozenset({"\r", "\n", "\t"})
# Characters whose per-character replacement (see _uncached_char_replacement)
# is the character itself: tab/LF/CR, printable ASCII, a few stable symbol and
# CJK blocks, punctuation common in postings and precomposed Hangul syllables.
# tests/test_morph_fast_paths.py checks every member of this class. Characters
# outside it are classified one distinct character at a time.
_POSSIBLY_CHANGED_CHARACTER = re.compile(
    r"[^\t\n\r\x20-\x7e\u00b7\u2013\u2014\u2018\u2019\u201c\u201d\u2022\u203b"
    r"\u2190-\u21ff\u2500-\u27bf\u3008-\u3011\u4e00-\u9fff\uac00-\ud7a3]"
)
# Characters without case: ASCII digits and punctuation, Hangul and CJK
# ideographs. re.IGNORECASE compiles an uncased literal character to an exact
# code point comparison, so a pattern chunk made only of them occurs verbatim
# in every match, and ``chunk not in text`` rules the pattern out without a scan.
_CASELESS_CHUNK = re.compile(
    r"[\x21-\x40\x5b-\x60\x7b-\x7e\u1100-\u11ff\u3131-\u318e\u4e00-\u9fff\uac00-\ud7a3]+"
)
_REPLACEMENT_CACHE: dict[str, str] = {}
_REPLACEMENT_CACHE_LIMIT = 1 << 16
# Views hold offsets only for texts that normalization or morphology changes,
# so 1024 entries stay below the three 512-entry tuple caches they replace.
_CACHE_SIZE = 1024

# (text, starts, ends): output character i comes from source[starts[i]:ends[i]].
# The offsets are ``range`` objects when output character i always comes from
# source character i, and tuples otherwise.
_View = tuple[str, Sequence[int], Sequence[int]]


@dataclass(frozen=True)
class SourceMatch:
    source: str
    start_offset: int
    end_offset: int

    def start(self) -> int:
        return self.start_offset

    def end(self) -> int:
        return self.end_offset

    def group(self, index: int = 0) -> str:
        if index != 0:
            raise IndexError("SourceMatch는 전체 일치만 제공합니다")
        return self.source[self.start_offset : self.end_offset]


def normalize(text: str) -> str:
    """Keep the source byte-for-character stable so returned offsets remain original."""
    return text


@lru_cache(maxsize=1024)
def pattern_to_regex(pattern: str) -> re.Pattern[str]:
    """Turn dictionary patterns into deterministic, whitespace-tolerant regexes."""
    if pattern.startswith("re:"):
        return re.compile(pattern[3:], re.IGNORECASE)
    chunks = re.split(r"(\s+)", unicodedata.normalize("NFC", pattern))
    expression = "".join(r"\s*" if chunk.isspace() else re.escape(chunk) for chunk in chunks)
    return re.compile(expression, re.IGNORECASE)


def _identity_offsets(length: int) -> tuple[range, range]:
    return range(length), range(1, length + 1)


def _morph_view(text: str) -> _View:
    """Apply MORPH_REWRITES; each target character maps back to its whole source."""
    found = _MORPH_SOURCE_PATTERN.search(text)
    if found is None:
        return (text, *_identity_offsets(len(text)))
    pieces: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    previous = 0
    for match in _MORPH_SOURCE_PATTERN.finditer(text, found.start()):
        start, end = match.span()
        if previous < start:
            pieces.append(text[previous:start])
            starts.extend(range(previous, start))
            ends.extend(range(previous + 1, start + 1))
        target = _MORPH_TARGETS[match.group()]
        pieces.append(target)
        starts.extend([start] * len(target))
        ends.extend([end] * len(target))
        previous = end
    if previous < len(text):
        pieces.append(text[previous:])
        starts.extend(range(previous, len(text)))
        ends.extend(range(previous + 1, len(text) + 1))
    return "".join(pieces), tuple(starts), tuple(ends)


def _morph_text_with_offsets(text: str) -> tuple[str, tuple[int, ...], tuple[int, ...]]:
    morph_text, starts, ends = _morph_view(text)
    return morph_text, tuple(starts), tuple(ends)


def _morph_plain(text: str) -> str:
    return _morph_view(text)[0]


def _uncached_char_replacement(character: str) -> str:
    # Normalization is applied to each character on its own, never to the
    # whole string: decomposed jamo or combining sequences stay uncomposed.
    if character in ZERO_WIDTH:
        return ""
    if character in _KEPT_CONTROLS:
        return character
    if character.isspace():
        return " "
    return unicodedata.normalize("NFKC", character)


def _char_replacement(character: str) -> str:
    replacement = _REPLACEMENT_CACHE.get(character)
    if replacement is None:
        replacement = _uncached_char_replacement(character)
        if len(_REPLACEMENT_CACHE) < _REPLACEMENT_CACHE_LIMIT:
            _REPLACEMENT_CACHE[character] = replacement
    return replacement


def _normalized_view(text: str) -> _View:
    """Drop zero-width characters, fold whitespace and NFKC each character."""
    candidates = _POSSIBLY_CHANGED_CHARACTER.findall(text)
    if not candidates:
        return (text, *_identity_offsets(len(text)))
    changed: dict[int, str] = {}
    resized = False
    for character in set(candidates):
        replacement = _char_replacement(character)
        if replacement != character:
            changed[ord(character)] = replacement
            resized = resized or len(replacement) != 1
    if not changed:
        return (text, *_identity_offsets(len(text)))
    normalized = text.translate(changed)
    if not resized:
        # Every character still yields exactly one character in place.
        return (normalized, *_identity_offsets(len(text)))
    starts: list[int] = []
    ends: list[int] = []
    previous = 0
    for match in _POSSIBLY_CHANGED_CHARACTER.finditer(text):
        replacement = changed.get(ord(match.group()))
        if replacement is None or len(replacement) == 1:
            continue
        position = match.start()
        starts.extend(range(previous, position))
        ends.extend(range(previous + 1, position + 1))
        starts.extend([position] * len(replacement))
        ends.extend([position + 1] * len(replacement))
        previous = position + 1
    starts.extend(range(previous, len(text)))
    ends.extend(range(previous + 1, len(text) + 1))
    return normalized, tuple(starts), tuple(ends)


def _normalized_text_with_offsets(
    text: str,
) -> tuple[str, tuple[int, ...], tuple[int, ...]]:
    normalized, starts, ends = _normalized_view(text)
    return normalized, tuple(starts), tuple(ends)


def _compose_views(normalized: _View) -> _View:
    """Run the morph rewrites on a normalized view, mapping back to the source."""
    normalized_text, source_starts, source_ends = normalized
    morph_text, morph_starts, morph_ends = _morph_view(normalized_text)
    if morph_text == normalized_text:
        return normalized
    if type(source_starts) is range:
        # Identity normalization offsets: source_starts[i] == i and
        # source_ends[i - 1] == i, so the composition is the morph view itself.
        return morph_text, morph_starts, morph_ends
    starts = tuple(source_starts[index] for index in morph_starts)
    ends = tuple(source_ends[index - 1] for index in morph_ends)
    return morph_text, starts, ends


def _match_text_with_offsets(
    text: str,
) -> tuple[str, tuple[int, ...], tuple[int, ...]]:
    match_text, starts, ends = _compose_views(_normalized_view(text))
    return match_text, tuple(starts), tuple(ends)


def _match_plain(text: str) -> str:
    return _morph_plain(_normalized_view(text)[0])


class _Presence(dict):
    """``presence[literal]`` is ``literal in text``, looked up once per literal.

    The rules and slots ask for the same literals of a posting again and again, and
    most of them are absent, which is the slowest answer of ``in``. A literal with a
    character the text does not have is ruled out by the set of its characters.
    """

    __slots__ = ("text", "characters")

    def __init__(self, text: str, characters: frozenset[str]) -> None:
        self.text = text
        self.characters = characters

    def __missing__(self, literal: str) -> bool:
        present = self[literal] = (
            self.characters.issuperset(literal) and literal in self.text
        )
        return present


# Remembering is slower than looking again in a text shorter than this.
_PRESENCE_MIN_CHARS = 128


def _presence(text: str, characters: frozenset[str]) -> Callable[[str], bool]:
    if len(text) < _PRESENCE_MIN_CHARS:
        return text.__contains__
    return _Presence(text, characters).__getitem__


class _TextViews:
    """The views of one text; unpacks as (normalized view differs, normalized view,
    match view differs, match view).

    The match view and the presence tables are built when they are first asked for:
    most lines and windows are only read as they are.
    """

    __slots__ = (
        "text", "normalized_differs", "normalized", "characters",
        "_matched", "_match_text", "_match_differs", "_contains",
        "_all_characters", "_in_normalized", "_in_match_text",
    )

    def __init__(self, text: str) -> None:
        self.text = text
        self.normalized = _normalized_view(text)
        self.normalized_differs = self.normalized[0] != text
        self.characters = frozenset(text)
        self._matched: _View | None = None
        self._match_text: str | None = None
        self._match_differs: bool | None = None
        self._contains: Callable[[str], bool] | None = None
        self._all_characters: frozenset[str] | None = None
        self._in_normalized: Callable[[str], bool] | None = None
        self._in_match_text: Callable[[str], bool] | None = None

    @property
    def matched(self) -> _View:
        if self._matched is None:
            self._matched = _compose_views(self.normalized)
        return self._matched

    @property
    def match_text(self) -> str:
        """The text of the match view, without working out where it comes from."""
        if self._match_text is None:
            self._match_text = _MORPH_SOURCE_PATTERN.sub(
                lambda match: _MORPH_TARGETS[match.group()], self.normalized[0]
            )
        return self._match_text

    @property
    def match_differs(self) -> bool:
        if self._match_differs is None:
            self._match_differs = self.match_text != self.text
        return self._match_differs

    @property
    def contains(self) -> Callable[[str], bool]:
        """``literal in text``."""
        if self._contains is None:
            self._contains = _presence(self.text, self.characters)
        return self._contains

    # The three below are for a text that normalization changes.

    @property
    def all_characters(self) -> frozenset[str]:
        """The characters of the text and of its normalized view."""
        if self._all_characters is None:
            self._all_characters = self.characters.union(self.normalized[0])
        return self._all_characters

    @property
    def in_normalized(self) -> Callable[[str], bool]:
        """``literal in normalized[0]``."""
        if self._in_normalized is None:
            text = self.normalized[0]
            self._in_normalized = _presence(text, frozenset(text))
        return self._in_normalized

    @property
    def in_match_text(self) -> Callable[[str], bool]:
        """``literal in match_text``."""
        if self._in_match_text is None:
            text = self.match_text
            self._in_match_text = _presence(text, frozenset(text))
        return self._in_match_text

    def __iter__(self) -> Iterator[Any]:
        return iter(
            (self.normalized_differs, self.normalized, self.match_differs, self.matched)
        )


# The offsets of a rewritten view take about 70 bytes per character, so a server
# that checks many long postings must not keep _CACHE_SIZE of them. Lines and
# sentences stay in an entry-bounded cache; longer texts (postings, sections)
# are kept up to a number of characters in total: enough for a few postings of
# 100,000 characters with their sections.
_SHORT_VIEW_CHARS = 512
_LONG_VIEWS: dict[str, _TextViews] = {}
_LONG_VIEW_CHARS_LIMIT = 500_000
_long_view_chars = 0


def _build_text_views(text: str) -> _TextViews:
    return _TextViews(text)


_short_text_views = lru_cache(maxsize=_CACHE_SIZE)(_build_text_views)


def _text_views(text: str) -> _TextViews:
    global _long_view_chars
    if len(text) <= _SHORT_VIEW_CHARS:
        return _short_text_views(text)
    views = _LONG_VIEWS.get(text)
    if views is None:
        views = _build_text_views(text)
        if _long_view_chars + len(text) > _LONG_VIEW_CHARS_LIMIT:
            _LONG_VIEWS.clear()
            _long_view_chars = 0
        _LONG_VIEWS[text] = views
        _long_view_chars += len(text)
    return views


def _required_literals(pattern: str) -> tuple[str, ...]:
    """Caseless chunks that every match of pattern_to_regex(pattern) contains verbatim."""
    if pattern.startswith("re:"):
        return ()
    # Mirrors pattern_to_regex: the non-whitespace chunks become escaped
    # literals joined by \s*, so each of them is part of every match.
    chunks = re.split(r"(\s+)", unicodedata.normalize("NFC", pattern))
    return tuple(chunk for chunk in chunks if _CASELESS_CHUNK.fullmatch(chunk))


_REQUIRED_REPEATS = (
    frozenset(
        getattr(_re_constants, name)
        for name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT")
        if hasattr(_re_constants, name)
    )
    if _re_constants is not None
    else frozenset()
)


def _collect_required_runs(
    items: object,
    runs: list[str],
    any_of: list[tuple[str, ...]] | None = None,
) -> None:
    run: list[str] = []
    for op, argument in items:  # type: ignore[attr-defined]
        if op == _re_constants.LITERAL and _CASELESS_CHUNK.fullmatch(chr(argument)):
            run.append(chr(argument))
            continue
        if run:
            runs.append("".join(run))
            run = []
        if op == _re_constants.BRANCH and any_of is not None:
            alternatives: list[str] = []
            for branch in argument[1]:
                if not isinstance(branch, _re_parser.SubPattern):
                    raise TypeError("unexpected regex parse tree")
                branch_runs: list[str] = []
                # A representative must occur in every match of this branch;
                # nested alternatives alone do not establish such a run.
                _collect_required_runs(branch, branch_runs)
                if not branch_runs:
                    break
                alternatives.append(max(branch_runs, key=len))
            else:
                if alternatives:
                    any_of.append(tuple(dict.fromkeys(alternatives)))
            continue
        # Only constructs that always match their body at least once are
        # entered; optional repeats and lookarounds are skipped.
        if op == _re_constants.SUBPATTERN:
            body = argument[3]
        elif op in _REQUIRED_REPEATS and argument[0] >= 1:
            body = argument[2]
        elif op == getattr(_re_constants, "ATOMIC_GROUP", None):
            body = argument
        else:
            continue
        if not isinstance(body, _re_parser.SubPattern):
            raise TypeError("unexpected regex parse tree")
        _collect_required_runs(body, runs, any_of)
    if run:
        runs.append("".join(run))


def _regex_required_conditions(
    expression: str,
) -> tuple[tuple[str, ...], tuple[tuple[str, ...], ...]]:
    """All-of and any-of caseless runs required by re.compile(expression, re.I).

    A match consumes each item of a sequence in order, so a run of uncased
    literal characters at sequence level (or inside a group or a repeat with
    a minimum of one) appears verbatim in the matched text. A required branch
    contributes an any-of condition only if every alternative has such a run.
    """
    if _re_parser is None:
        return (), ()
    runs: list[str] = []
    any_of: list[tuple[str, ...]] = []
    try:
        _collect_required_runs(_re_parser.parse(expression, re.IGNORECASE), runs, any_of)
    except Exception:  # an unknown parse tree only loses the prefilter
        return (), ()
    return tuple(dict.fromkeys(runs)), tuple(dict.fromkeys(any_of))


def _regex_required_literals(expression: str) -> tuple[str, ...]:
    """Caseless literal runs that every match of re.compile(expression, re.I) contains."""
    return _regex_required_conditions(expression)[0]


@lru_cache(maxsize=_CACHE_SIZE)
def _pattern_conditions(
    pattern: str,
) -> tuple[bool, tuple[str, ...], tuple[tuple[str, ...], ...]]:
    """(is a raw regex, required all-of runs, required any-of runs), without compiling
    the pattern: most patterns are ruled out by them in every posting."""
    if pattern.startswith("re:"):
        return True, *_regex_required_conditions(pattern[3:])
    return False, _required_literals(pattern), ()


_FIRST_CHARACTERS = 4  # how many characters of a match _match_starts looks at
# A class with more characters than this (a range of syllables, \s, \w) occurs so
# often that trying the regex at each of them costs more than its own scan.
_START_CLASS_LIMIT = 40
# What re.IGNORECASE lets a letter match besides its other case.
_EXTRA_CASES = {"i": "\u0130\u0131", "k": "\u212a", "s": "\u017f"}


def _class_members(op: object, argument: object) -> set[str] | None:
    """The characters one parsed item can match as members of a regex character class,
    None when they are not a short list. Case is spelled out, as re.IGNORECASE sees it."""
    if op == _re_constants.IN:
        members: set[str] = set()
        for inner in argument:  # type: ignore[attr-defined]
            part = _class_members(*inner)
            if part is None:
                return None
            members |= part
        return members
    if op == _re_constants.RANGE:
        low, high = argument  # type: ignore[misc]
        if high - low >= _START_CLASS_LIMIT:
            return None
        return _class_members(
            _re_constants.IN, [(_re_constants.LITERAL, code) for code in range(low, high + 1)]
        )
    if op == _re_constants.CATEGORY:
        if argument == _re_constants.CATEGORY_DIGIT:
            return {r"\d"}
        if argument == _re_constants.CATEGORY_SPACE:
            return {r"\s"}
        return None
    if op == _re_constants.LITERAL:
        character = chr(argument)  # type: ignore[arg-type]
        if character.isascii() and character.isalpha():
            lower = character.lower()
            return {lower, lower.upper(), *_EXTRA_CASES.get(lower, "")}
        if character == character.lower() == character.upper():
            return {re.escape(character)}
    return None


def _first_characters(
    items: object, starts: set[int], classes: list[set[str] | None]
) -> set[int]:
    """Collect what can stand at each of the first characters of a match.

    ``starts`` are the numbers of characters a match can hold before ``items``, up to
    _FIRST_CHARACTERS; returned are those after them. An item that is not understood
    raises, and None in ``classes`` stands for any character.
    """
    for op, argument in items:  # type: ignore[attr-defined]
        if op in (_re_constants.AT, _re_constants.ASSERT, _re_constants.ASSERT_NOT):
            continue  # Zero width: ignoring it can only admit more starts.
        if op == _re_constants.BRANCH:
            starts = set().union(
                *(_first_characters(branch, starts, classes) for branch in argument[1])
            )
        elif op == _re_constants.SUBPATTERN:
            if argument[1] or argument[2]:
                raise ValueError("inline flags")
            starts = _first_characters(argument[3], starts, classes)
        elif op == getattr(_re_constants, "ATOMIC_GROUP", None):
            starts = _first_characters(argument, starts, classes)
        elif op in _REQUIRED_REPEATS or op in (
            _re_constants.MAX_REPEAT, _re_constants.MIN_REPEAT
        ):
            least, most, body = argument
            ends = set(starts) if least == 0 else set()
            repeated = starts
            for count in range(1, int(most) + 1):
                following = _first_characters(body, repeated, classes)
                if count >= least or following == repeated:
                    ends |= following
                if following == repeated:
                    break  # Every further repetition adds the same.
                repeated = following
            starts = ends
        elif op in (
            _re_constants.LITERAL, _re_constants.NOT_LITERAL, _re_constants.IN, _re_constants.ANY
        ):
            members = _class_members(op, argument)
            for start in starts:
                if start < _FIRST_CHARACTERS:
                    known = classes[start]
                    classes[start] = None if known is None or members is None else known | members
            starts = {min(start + 1, _FIRST_CHARACTERS) for start in starts}
        else:
            raise ValueError("unexpected regex parse tree")
    return starts


def _begins_caseless(items: object) -> bool:
    """Whether the re module already searches for the first character of the regex: it
    begins with a caseless literal or class, or with alternatives that all do."""
    while len(items) and items[0][0] == _re_constants.SUBPATTERN:  # type: ignore
        items = items[0][1][3]  # type: ignore[index]
    if not len(items):  # type: ignore[arg-type]
        return False
    op, argument = items[0]  # type: ignore[index]
    if op == _re_constants.BRANCH:
        return all(
            len(branch) and branch[0][0] == _re_constants.LITERAL and _begins_caseless(branch)
            for branch in argument[1]
        )
    if op not in (_re_constants.LITERAL, _re_constants.IN):
        return False
    members = _class_members(op, argument)
    return members is not None and not any(member.isalpha() and member.isascii() for member in members)


@lru_cache(maxsize=_CACHE_SIZE)
def _match_starts(expression: str) -> re.Pattern[str] | None:
    """A regex that finds, one character at a time, every place where a match of
    re.compile(expression, re.I) can start; None when there is no short list of first
    characters or the regex begins with one.

    The search of the re module tries a regex at every character unless it begins
    with a caseless literal or class. The rules mostly begin with a lookbehind, an
    optional word or "AI", and are read from the start of every posting.
    """
    if _re_parser is None:
        return None
    classes: list[set[str] | None] = [set() for _ in range(_FIRST_CHARACTERS)]
    try:
        parsed = _re_parser.parse(expression, re.IGNORECASE)
        if parsed.state.flags & ~(re.IGNORECASE | re.UNICODE) or _begins_caseless(parsed):
            return None
        if len(parsed) and parsed[0][0] == _re_constants.AT:
            return None  # "^" already fails at once almost everywhere.
        shortest = min(_first_characters(parsed, {0}, classes))
    except Exception:  # an unknown parse tree only loses the shortcut
        return None
    first = classes[0]
    if not shortest or not first or r"\s" in first:
        return None
    if len(first) + 9 * (r"\d" in first) > _START_CLASS_LIMIT:
        return None
    following = "".join(
        r"[\s\S]" if members is None else f"[{''.join(sorted(members))}]"
        for members in classes[1:shortest]
    )
    return re.compile(f"[{''.join(sorted(first))}]" + (f"(?={following})" if following else ""))


def _matches_from_starts(
    regex: re.Pattern[str], starts: re.Pattern[str], text: str
) -> Iterator[re.Match[str]]:
    # A match holds at least one character, so the next one starts at its end or later.
    # Pattern.match(text, position) sees the text before position, as finditer does.
    end = 0
    for start in starts.finditer(text):
        position = start.start()
        if position >= end:
            match = regex.match(text, position)
            if match is not None:
                end = match.end()
                yield match


@lru_cache(maxsize=_CACHE_SIZE)
def _pattern_plan(
    pattern: str,
) -> tuple[bool, re.Pattern[str], tuple[str, ...], tuple[tuple[str, ...], ...]]:
    """(is a raw regex, compiled pattern, required all-of runs, required any-of runs)."""
    is_regex, required, any_of = _pattern_conditions(pattern)
    return is_regex, pattern_to_regex(pattern), required, any_of


@lru_cache(maxsize=_CACHE_SIZE)
def _view_pattern(pattern: str) -> tuple[str, tuple[str, ...]]:
    """A literal pattern as it reads in the match view, and its required literals."""
    plain = _match_plain(pattern)
    return plain, _required_literals(plain)


@lru_cache(maxsize=_CACHE_SIZE)
def _match_view_plan(pattern: str) -> tuple[re.Pattern[str], tuple[str, ...]]:
    """Compiled literal pattern for the match view and its required literals."""
    plain, required = _view_pattern(pattern)
    return pattern_to_regex(plain), required


_REWRITE_TARGET_CHARACTERS = frozenset("".join(_MORPH_TARGETS.values()))
# Without the "+" of _CASELESS_CHUNK: a run inside a run would be split in every way.
_ASCII_OR_CASELESS = re.compile(rf"(?:[\x00-\x7f]|{_CASELESS_CHUNK.pattern[:-1]})+")


@lru_cache(maxsize=_CACHE_SIZE)
def _needs_match_view(pattern: str) -> bool:
    """Whether a literal pattern can match only after the morph rewrites, in a text
    that normalization leaves as it is.

    There the match view is the text with each rewrite source replaced by its target.
    A match in the view that holds no target character lies between two rewrites, so
    the text has the same characters there, and the scan of the text reports it unless
    an earlier match of the same pattern overlaps it. That takes a pattern whose end
    is also its beginning ("가 나 가"), or one that starts or ends with whitespace.
    """
    literal = unicodedata.normalize("NFC", pattern)
    characters = "".join(literal.split()).lower()
    return (
        not characters
        or literal != literal.strip()
        or _match_plain(pattern) != literal
        or not _REWRITE_TARGET_CHARACTERS.isdisjoint(characters)
        or _ASCII_OR_CASELESS.fullmatch(characters) is None
        or any(characters.endswith(characters[:size]) for size in range(1, len(characters)))
    )


def _admits(
    text: str, required: tuple[str, ...], required_any_of: tuple[tuple[str, ...], ...]
) -> bool:
    """True unless a required literal or every literal of an any-of group is missing."""
    for literal in required:
        if literal not in text:
            return False
    for group in required_any_of:
        for literal in group:
            if literal in text:
                break
        else:
            return False
    return True


# Building _match_starts takes about as long as reading this many characters without it.
_STARTS_AFTER_CHARS = 20_000
# A shorter text is read faster without them.
_STARTS_MIN_CHARS = 64


class _Scanner:
    """``scanner(text)`` is ``regex.finditer(text)`` for one pattern.

    The pattern is compiled when a text first admits it, and its _match_starts are
    used once it has read enough text to pay for them: compiling every rule took most
    of the first check of a new process.
    """

    __slots__ = ("pattern", "regex", "starts", "unread")

    def __init__(self, pattern: str) -> None:
        self.pattern = pattern
        self.regex: re.Pattern[str] | None = None
        self.starts: re.Pattern[str] | None = None
        self.unread = _STARTS_AFTER_CHARS

    def __call__(self, text: str) -> Iterator[re.Match[str]]:
        regex = self.regex
        if regex is None:
            regex = self.regex = _pattern_plan(self.pattern)[1]
        if len(text) < _STARTS_MIN_CHARS:
            return regex.finditer(text)
        if self.unread > 0:
            self.unread -= len(text)
            if self.unread <= 0 and regex is pattern_to_regex(self.pattern):
                self.starts = _match_starts(regex.pattern)
        if self.starts is None:
            return regex.finditer(text)
        return _matches_from_starts(regex, self.starts, text)


_SCANNERS: dict[str, _Scanner] = {}


def _scanner(pattern: str) -> _Scanner:
    scanner = _SCANNERS.get(pattern)
    if scanner is None:
        if len(_SCANNERS) >= _LIST_PLAN_LIMIT:
            _SCANNERS.clear()
        scanner = _SCANNERS[pattern] = _Scanner(pattern)
    return scanner


# Syllables of most postings, most common first. Only the speed depends on them.
_COMMON_SYLLABLES = (
    "기간용사수접시일자지고채제무근항형내건조업여별경대력직태종관역성비리상학원저목최급인금작방법집모율카테민이진정천생후복료보주가우문메"
    "월연공규소스군및부차로면도등서계장전회능험식당의산다중명교니에신충합영봉동입북한하약결출격재운팩분세개단선과설통포휴요는년증행"
)
_COMMONNESS = {
    character: len(_COMMON_SYLLABLES) - index
    for index, character in enumerate(_COMMON_SYLLABLES)
}


def _entry_gate(
    required: tuple[str, ...],
    any_of: tuple[tuple[str, ...], ...],
    view_required: tuple[str, ...] | None,
) -> frozenset[str] | None:
    """Characters of which a text must hold at least one for the pattern to match it or
    its match view, chosen to be rare; None when there are no such characters."""

    def rarest(literals: tuple[str, ...], excluded: frozenset[str]) -> tuple[int, set[str]]:
        choices = [
            (_COMMONNESS.get(character, 0) + 1, character)
            for literal in literals for character in literal if character not in excluded
        ]
        return (min(choices)[0], {min(choices)[1]}) if choices else (0, set())

    gates = [rarest(required, frozenset())]
    for group in any_of:
        each = [rarest((literal,), frozenset()) for literal in group]
        if all(characters for _, characters in each):
            gates.append((sum(cost for cost, _ in each), set().union(*(c for _, c in each))))
    gates = [gate for gate in gates if gate[1]]
    if not gates:
        return None
    gate = min(gates, key=lambda choice: choice[0])[1]
    if view_required is not None:
        # The match view has every character of the text that no rewrite put there.
        in_view = rarest(view_required, _REWRITE_TARGET_CHARACTERS)[1]
        if not in_view:
            return None
        gate = gate | in_view
    return frozenset(gate)


# (_entry_gate, pattern, first literal to look for, the other required all-of runs, required any-of
# runs, scanner, and for _needs_match_view the scanner and the required literals of the
# match view). The first literal is the longest required run, or "" (part of every
# text) without one.
_Entry = tuple[
    frozenset[str] | None,
    str,
    str,
    tuple[str, ...],
    tuple[tuple[str, ...], ...],
    _Scanner,
    tuple[_Scanner, tuple[str, ...]] | None,
]
# (the union of the gates, None when an entry has none; the entries)
_ListPlan = tuple[frozenset[str] | None, tuple[_Entry, ...]]
_LIST_PLAN_LIMIT = 4096
_LIST_PLANS: dict[tuple[str, ...], _ListPlan] = {}
_ENTRIES: dict[str, _Entry] = {}
# Results of _collect_matches for texts of at least this many characters, by
# (text, patterns). The engine and the slot extractor scan the same section or
# posting text with the same pattern list several times per check; shorter
# texts are cheaper to scan again than to cache.
_RESULTS: dict[
    tuple[str, tuple[str, ...]], dict[tuple[int, int], re.Match[str] | SourceMatch]
] = {}
_RESULT_MIN_CHARS = 128
_RESULT_LIMIT = _CACHE_SIZE
# A match takes about 300 bytes; a repetitive text can hold thousands per result.
_RESULT_MATCH_LIMIT = 100_000
_result_matches = 0
# The _pattern_plan the cached list plans and results were built with; a
# replaced _pattern_plan (tests patch it) invalidates them.
_list_plan_source: object = None


def _forget_plans() -> None:
    global _list_plan_source, _result_matches
    _LIST_PLANS.clear()
    _ENTRIES.clear()
    _SCANNERS.clear()
    _RESULTS.clear()
    _result_matches = 0
    _list_plan_source = _pattern_plan


def _entry(pattern: str) -> _Entry:
    entry = _ENTRIES.get(pattern)
    if entry is None:
        is_regex, required, required_any_of = _pattern_conditions(pattern)
        first = max(required, key=len) if required else ""
        others = tuple(literal for literal in required if literal != first)
        in_view = None
        if not is_regex and _needs_match_view(pattern):
            plain, view_required = _view_pattern(pattern)
            in_view = _scanner(plain), view_required
        entry = (
            _entry_gate(required, required_any_of, in_view and in_view[1]),
            pattern, first, others, required_any_of, _scanner(pattern), in_view,
        )
        if len(_ENTRIES) >= _LIST_PLAN_LIMIT:
            _ENTRIES.clear()
        _ENTRIES[pattern] = entry
    return entry


def _build_list_plan(patterns: tuple[str, ...]) -> _ListPlan:
    entries = tuple(map(_entry, patterns))
    gates = [entry[0] for entry in entries]
    list_gate = (
        None if None in gates else frozenset().union(*(gate for gate in gates if gate))
    )
    return list_gate, entries


def _list_plan(key: tuple[str, ...]) -> _ListPlan:
    plan = _LIST_PLANS.get(key)
    if plan is None:
        if len(_LIST_PLANS) >= _LIST_PLAN_LIMIT:
            _LIST_PLANS.clear()
        plan = _LIST_PLANS[key] = _build_list_plan(key)
    return plan


def _collect_matches(
    text: str,
    patterns: Sequence[str],
) -> dict[tuple[int, int], re.Match[str] | SourceMatch]:
    # The returned dict may be shared through _RESULTS: callers only read it.
    global _result_matches
    if _list_plan_source is not _pattern_plan:
        _forget_plans()
    key = tuple(patterns)
    if len(text) < _RESULT_MIN_CHARS:
        return _scan_matches(text, key)
    result_key = (text, key)
    found = _RESULTS.get(result_key)
    if found is None:
        found = _scan_matches(text, key)
        if len(_RESULTS) >= _RESULT_LIMIT or _result_matches + len(found) > _RESULT_MATCH_LIMIT:
            _RESULTS.clear()
            _result_matches = 0
        _RESULTS[result_key] = found
        _result_matches += len(found)
    return found


def _scan_matches(
    text: str,
    key: tuple[str, ...],
) -> dict[tuple[int, int], re.Match[str] | SourceMatch]:
    # Keyed by (start, end): group(0) is always text[start:end] for raw and
    # source matches alike, so the span alone identifies a duplicate. The first
    # match found for a span is kept. A pattern is only scanned when the text
    # contains every required literal and at least one literal from each
    # required any-of group; otherwise it cannot match.
    return _scan_plan(text, _LIST_PLANS.get(key) or _list_plan(key), _text_views(text))


def _scan_plan(
    text: str,
    list_plan: _ListPlan,
    views: _TextViews,
) -> dict[tuple[int, int], re.Match[str] | SourceMatch]:
    list_gate, plan = list_plan
    if views.normalized_differs:
        return _scan_normalized(text, list_plan, views)
    characters = views.characters
    if list_gate is not None and list_gate.isdisjoint(characters):
        return {}
    contains = views.contains
    view_differs: bool | None = None
    match_text = ""
    found: dict[tuple[int, int], re.Match[str] | SourceMatch] = {}
    for gate, _, first, others, any_of, scanner, in_view in plan:
        if gate is not None and gate.isdisjoint(characters):
            continue
        if contains(first) and (not others or all(map(contains, others))):
            for group in any_of:
                for literal in group:
                    if contains(literal):
                        break
                else:
                    break
            else:
                for match in scanner(text):
                    span = match.span()
                    if span not in found:
                        found[span] = match
        if in_view is not None:
            if view_differs is None:
                view_differs = views.match_differs
                match_text = views.match_text
            if view_differs:
                scanner, required = in_view
                for literal in required:
                    if literal not in match_text:
                        break
                else:
                    _scan_view(text, scanner, views.matched, found)
    return found


def _scan_view(
    text: str,
    scanner: _Scanner,
    view: _View,
    found: dict[tuple[int, int], re.Match[str] | SourceMatch],
) -> None:
    search_text, search_starts, search_ends = view
    for match in scanner(search_text):
        start, end = match.span()
        if start == end:
            continue
        span = (search_starts[start], search_ends[end - 1])
        if span not in found:
            found[span] = SourceMatch(text, *span)


def _holds_all(
    contains: Callable[[str], bool],
    first: str,
    others: tuple[str, ...],
    any_of: tuple[tuple[str, ...], ...],
) -> bool:
    """_admits with a presence table in place of the text."""
    if not contains(first) or (others and not all(map(contains, others))):
        return False
    for group in any_of:
        for literal in group:
            if contains(literal):
                break
        else:
            return False
    return True


def _scan_normalized(
    text: str,
    list_plan: _ListPlan,
    views: _TextViews,
) -> dict[tuple[int, int], re.Match[str] | SourceMatch]:
    """_scan_matches for a text with compatibility or invisible characters."""
    # A gate character stands in the text or in its match view, and the match view
    # has no such character that the normalized view lacks (see _entry_gate).
    list_gate, plan = list_plan
    characters = views.all_characters
    if list_gate is not None and list_gate.isdisjoint(characters):
        return {}
    in_normalized = views.in_normalized
    found: dict[tuple[int, int], re.Match[str] | SourceMatch] = {}
    for gate, pattern, first, others, any_of, scanner, in_view in plan:
        if gate is not None and gate.isdisjoint(characters):
            continue
        # A raw regex can miss a normalized candidate in its own lookahead
        # and incorrectly consume a later protective phrase. Once
        # compatibility or invisible characters are present, the
        # normalized view is authoritative for regex candidates and
        # exclusions alike.
        # Regex exclusions must see the same NFKC/zero-width-normalized
        # view as literal candidates. Otherwise a full-width or invisible
        # normalized candidate can be found while its adjacent "do not
        # collect" expression is tested only against the raw text and
        # becomes a false positive.
        if pattern.startswith("re:"):
            if _holds_all(in_normalized, first, others, any_of):
                _scan_view(text, scanner, views.normalized, found)
            continue
        if in_view is None:
            # Neither normalization nor a rewrite touches a character of this pattern
            # (_needs_match_view), so what the text or its match view holds of it, the
            # normalized view holds too.
            if not _holds_all(in_normalized, first, others, any_of):
                continue
            view_scanner = scanner
            in_match_view = True
        else:
            view_scanner, view_required = in_view
            in_match_view = all(map(views.in_match_text, view_required))
        if _holds_all(views.contains, first, others, any_of):
            for match in scanner(text):
                span = match.span()
                if span not in found:
                    found[span] = match
        if in_match_view and views.match_differs:
            _scan_view(text, view_scanner, views.matched, found)
    return found


def _possible_patterns(text: str, patterns: Sequence[str]) -> Sequence[str]:
    """The patterns that can match somewhere in text, or in a part of it that starts and
    ends at whitespace: the others miss a literal that every match of them contains."""
    views = _text_views(text)
    list_gate, plan = _list_plan(tuple(patterns))
    if views.normalized_differs:
        characters = views.all_characters
        return [
            entry[1] for entry in plan
            if entry[0] is None or not entry[0].isdisjoint(characters)
        ]
    characters = views.characters
    if list_gate is not None and list_gate.isdisjoint(characters):
        return []
    contains = views.contains
    possible: list[str] = []
    for gate, pattern, first, others, any_of, _, in_view in plan:
        if gate is not None and gate.isdisjoint(characters):
            continue
        if contains(first) and (not others or all(map(contains, others))):
            for group in any_of:
                for literal in group:
                    if contains(literal):
                        break
                else:
                    break
            else:
                possible.append(pattern)
                continue
        if in_view is not None and _admits(views.match_text, in_view[1], ()):
            possible.append(pattern)
    return possible


def find_first(
    text: str,
    patterns: Sequence[str],
) -> re.Match[str] | SourceMatch | None:
    found = _collect_matches(text, patterns)
    return found[min(found)] if found else None


def find_matches(
    text: str,
    patterns: Sequence[str],
) -> list[re.Match[str] | SourceMatch]:
    # Spans are unique, so ordering by span equals the (start, end, group(0)) order.
    found = _collect_matches(text, patterns)
    return [found[span] for span in sorted(found)]


_RECENT_TEXTS = 8
_RECENT_MATCH_LIMIT = 5_000


class PatternLists:
    """find_matches of many pattern lists on one text.

    The engine reads every posting with every rule: the plans are looked up once, and
    lists that several rules share are scanned once per posting.
    """

    def __init__(self, lists: Iterable[Sequence[str]]) -> None:
        keys = [tuple(patterns) for patterns in lists]
        self._distinct = list(dict.fromkeys(keys))
        self._positions = [self._distinct.index(key) for key in keys]
        self._plans: list[_ListPlan] = []
        self._plan_source: object = None
        self._recent: dict[str, list[list[re.Match[str] | SourceMatch]]] = {}

    def find_matches(self, text: str) -> list[list[re.Match[str] | SourceMatch]]:
        """One result per list, in order; equal lists share one, so only read them."""
        if self._plan_source is not _pattern_plan:
            if _list_plan_source is not _pattern_plan:
                _forget_plans()
            self._plans = [_build_list_plan(key) for key in self._distinct]
            self._plan_source = _pattern_plan
            self._recent.clear()
        # The question tools check the posting they have just checked once more.
        recent = self._recent.get(text)
        if recent is not None:
            return recent
        views = _text_views(text)
        results = []
        for plan in self._plans:
            found = _scan_plan(text, plan, views)
            results.append([found[span] for span in sorted(found)] if found else [])
        if sum(map(len, results)) <= _RECENT_MATCH_LIMIT:
            if len(self._recent) >= _RECENT_TEXTS:
                self._recent.clear()
            recent = self._recent[text] = [results[position] for position in self._positions]
            return recent
        return [results[position] for position in self._positions]


# How many characters past the end of an exclusion or context-group window the
# search for a term's start and the bounded retry in _window_spans may read.
# Assertions of the match that is kept otherwise read the whole text. See
# docs/exclusion-window-2026-10-23.md.
EXCLUDE_LOOKAHEAD = 1024
_BOUNDED: dict[tuple[re.Pattern[str], int], re.Pattern[str] | None] = {}
_BOUNDED_LIMIT = 4096
# Global inline flags such as "(?i)" may only open a pattern, so they stay in
# front of the group that wraps the rest.
_LEADING_FLAGS = re.compile(r"(?:\(\?[aiLmsux]+\))+")


def _bounded_regex(regex: re.Pattern[str], remaining: int) -> re.Pattern[str] | None:
    """regex, accepted only where at least ``remaining`` characters follow its match.

    None when the pattern cannot be wrapped: a verbose pattern (a trailing
    comment would swallow the added lookahead) or one that does not compile.
    """
    key = (regex, remaining)
    if key in _BOUNDED:
        return _BOUNDED[key]
    if len(_BOUNDED) >= _BOUNDED_LIMIT:
        _BOUNDED.clear()
    bounded = None
    if not regex.flags & re.VERBOSE:
        leading = _LEADING_FLAGS.match(regex.pattern)
        flags = leading.group() if leading else ""
        body = regex.pattern[len(flags) :]
        try:
            bounded = re.compile(
                f"{flags}(?:{body})(?=[\\s\\S]{{{remaining}}})", regex.flags
            )
        except re.error:
            bounded = None
    _BOUNDED[key] = bounded
    return bounded


def _window_spans(
    regex: re.Pattern[str], text: str, left: int, right: int
) -> Iterator[tuple[int, int]]:
    """Matches of regex in ``text`` that start and end inside [left, right].

    Like finditer on ``text[left:right]`` (left to right, each search resuming
    at the end of the previous match), except that lookarounds, ``^`` and
    ``$`` read the text itself instead of a copy cut at the window. A start is
    one that a search of text[:limit] finds, limit being ``right`` plus
    EXCLUDE_LOOKAHEAD. The match kept there is regex.match on the whole text
    when it ends by ``right``; when it runs past ``right``, the first match at
    the same start that ends by ``right`` with assertions reading text[:limit].
    A pattern that _bounded_regex cannot wrap falls back to the match on
    text[:right], as the check before 2026-10-23 did.
    """
    limit = min(len(text), right + EXCLUDE_LOOKAHEAD)
    position = left
    while position <= right:
        found = regex.search(text, position, limit)
        if found is None:
            return
        start = found.start()
        if start > right:
            return
        match = regex.match(text, start)
        if match is not None and match.end() > right:
            bounded = _bounded_regex(regex, limit - right)
            if bounded is None:
                match = regex.match(text, start, right)
            else:
                match = bounded.match(text, start, limit)
        if match is None:
            position = start + 1
            continue
        end = match.end()
        yield start, end
        position = end if end > start else start + 1


def _window_admits(
    text: str,
    left: int,
    right: int,
    required: tuple[str, ...],
    required_any_of: tuple[tuple[str, ...], ...],
) -> bool:
    """_admits for text[left:right] without copying it."""
    for literal in required:
        if text.find(literal, left, right) < 0:
            return False
    for group in required_any_of:
        for literal in group:
            if text.find(literal, left, right) >= 0:
                break
        else:
            return False
    return True


def _term_in_window(
    text: str, left: int, right: int, pattern: str, overlap: tuple[int, int] | None
) -> bool:
    """Whether pattern matches inside [left, right] of text (and overlaps ``overlap``).

    The views and the scans follow _scan_matches: a raw regex reads the
    normalized view once the text has compatibility or invisible characters,
    a literal pattern reads the text and its match view. Views come from the
    whole text, and window offsets are mapped into each view.
    """
    # The pattern is compiled only for a window that holds its required literals.
    is_regex, required, required_any_of = _pattern_conditions(pattern)
    views = _text_views(text)
    if is_regex and views.normalized_differs:
        return _term_in_view(
            views.normalized, left, right, pattern, required, required_any_of, overlap
        )
    if _window_admits(text, left, right, required, required_any_of):
        for start, end in _window_spans(_pattern_plan(pattern)[1], text, left, right):
            if overlap is None or (start < overlap[1] and end > overlap[0]):
                return True
    if is_regex or not views.match_differs:
        return False
    plain, view_required = _view_pattern(pattern)
    return _term_in_view(views.matched, left, right, plain, view_required, (), overlap)


def _term_in_view(
    view: _View,
    left: int,
    right: int,
    pattern: str,
    required: tuple[str, ...],
    required_any_of: tuple[tuple[str, ...], ...],
    overlap: tuple[int, int] | None,
) -> bool:
    """_term_in_window for one rewritten view of the text."""
    search_text, starts, ends = view
    if type(starts) is range:
        view_left, view_right = left, right
    else:
        # View characters wholly from source[left:right]: offsets only grow.
        view_left = bisect_left(starts, left)
        view_right = bisect_right(ends, right)
        if view_right < view_left:
            return False
    if not _window_admits(search_text, view_left, view_right, required, required_any_of):
        return False
    for start, end in _window_spans(
        _pattern_plan(pattern)[1], search_text, view_left, view_right
    ):
        # As in _scan_view, a view keeps only non-empty matches.
        if start == end:
            continue
        if overlap is None or (starts[start] < overlap[1] and ends[end - 1] > overlap[0]):
            return True
    return False


def is_excluded(text: str, start: int, end: int, excludes: list[dict]) -> bool:
    for exclusion in excludes:
        window = int(exclusion.get("window", 0))
        left = max(0, start - window)
        right = min(len(text), end + window)
        overlap = (start, end) if exclusion.get("overlap_candidate") else None
        # The term is looked for first: it is rarely there, and the candidate filter
        # alone excludes nothing.
        if _term_in_window(text, left, right, str(exclusion["term"]), overlap):
            candidate = exclusion.get("candidate")
            if not candidate or find_first(text[start:end], [str(candidate)]) is not None:
                return True
    return False


def found_in_window(text: str, left: int, right: int, patterns: list[str]) -> bool:
    """Whether a pattern matches inside [left, right] of text.

    find_first on text[left:right], except that lookarounds, ``^`` and ``$``
    read the text itself, as in is_excluded.
    """
    return any(
        _term_in_window(text, left, right, str(pattern), None) for pattern in patterns
    )
