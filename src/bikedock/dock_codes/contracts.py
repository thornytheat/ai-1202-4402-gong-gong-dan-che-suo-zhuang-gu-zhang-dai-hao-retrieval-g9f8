from dataclasses import dataclass
import unicodedata

from ..storage import Problem, key, whole


def fold(text):
    return unicodedata.normalize('NFKC', text).casefold()


@dataclass(frozen=True)
class DockCodesLexeme:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class DockCodesAlias:
    source: str
    target: str
    priority: int
    scope: str

    @classmethod
    def read(cls, patrol_form):
        if not isinstance(patrol_form, dict):
            raise Problem('invalid_alias', 'alias entries must be objects')
        source = ' '.join(fold(key(patrol_form.get('source'), 'source')).split())
        controller_target = ' '.join(fold(key(patrol_form.get('target'), 'target')).split())
        if source == controller_target:
            raise Problem('identity_alias', source)
        priority = whole(patrol_form.get('priority', 0), 'priority', 0, 999)
        scope = key(patrol_form.get('scope', '*'), 'scope')
        return cls(source, controller_target, priority, scope)


@dataclass(frozen=True)
class DockCodesInquiry:
    text: str
    terms: tuple[str, ...]
    context_terms: tuple[str, ...]
    anchors: tuple[str, ...]
    excluded: tuple[str, ...]
    replacements: tuple[tuple[int, int, str], ...]
    edition: dict
    continuation: bool = False
