"""Fixture projects that start with two translations, for the tests of work that spans editions."""

from contextlib import contextmanager

from kanava.contracts import EditionCreate
from kanava.projects import Projects

OTHER = "Translation B"


@contextmanager
def two_translations(other_language=None):
    """Projects created inside start with two translations, made by their first run.

    A new project has one translation. A run covers several once a project holds more than one and its
    source is corrected; these fixtures exercise such a run from the first import. The added edition is
    made first, in the project's language unless another is given, and its name lists it second: the
    project's own "Translation" stays the one the project opens on.
    """
    default = Projects.default_editions

    def both(self, db, project, source, language):
        other = self.add_edition_in(
            db,
            project.project_id,
            EditionCreate(
                name=OTHER,
                language=other_language or language,
                source_edition_id=source.source_edition_id,
                text_version_id=source.active_text_version_id,
            ),
        )
        return [other, *default(self, db, project, source, language)]

    Projects.default_editions = both
    try:
        yield
    finally:
        Projects.default_editions = default
