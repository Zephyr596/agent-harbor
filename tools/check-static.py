#!/usr/bin/env python3
"""Parse repository Python/JSON, check local documentation links and translation freshness, without services."""
import ast
import hashlib
import json
import re
from pathlib import Path

TRANSLATION_SOURCE = re.compile(r'source SHA-256 `([0-9a-f]{16})`')


def check_translation(root, name):
    """An English translation X.en.md records the SHA-256 prefix of X.md it was made from."""
    match = TRANSLATION_SOURCE.search((root / name).read_text())
    if not match:
        raise SystemExit('Translation lacks a source SHA-256 header: ' + name)
    source = name[:-len('.en.md')] + '.md'
    if not (root / source).is_file():
        raise SystemExit('Translation source missing for ' + name + ': ' + source)
    current = hashlib.sha256((root / source).read_bytes()).hexdigest()[:16]
    if match.group(1) != current:
        raise SystemExit(
            'Translation out of date: ' + name + ' was made from a different ' + source
            + '. Update the translation, then set its source SHA-256 to ' + current
        )


def main():
    root = Path(__file__).resolve().parents[1]
    names = [line.split('  ', 1)[1] for line in (root / 'checksums.sha256').read_text().splitlines()]
    for name in names:
        path = root / name
        if path.suffix in ('.py', '.pyw'):
            ast.parse(path.read_text(), filename=name)
        elif path.suffix == '.json':
            json.loads(path.read_text())
        elif path.suffix == '.md':
            for ref in re.findall(r'\]\(([^)]+)\)', path.read_text()):
                if ':' not in ref and not ref.startswith('#'):
                    target = path.parent / ref.split('#', 1)[0]
                    if not target.exists():
                        raise SystemExit('Broken link in ' + name + ': ' + ref)
            if name.endswith('.en.md'):
                check_translation(root, name)
    print('Python/JSON syntax, local Markdown targets and translation sources passed')


if __name__ == '__main__':
    main()
