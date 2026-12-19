#!/usr/bin/env python3
"""Freeze explicit CSS webfonts before adaptation, then verify their identity offline.

Standard library only. Limits: 256 HTML/CSS sources, 128 downloads, 5 MiB
per local source, 2 MiB per remote CSS, 20 MiB per font, 100 MiB total
network data, and 15 seconds per request. Existing license files are untouched.
CSS escapes in URLs, local() aliases, font shorthand, indirect font-family
values (var/env), and HTML <base> are rejected rather than guessed. The manifest
must be a JSON file inside the project. Font-family, font-weight and font-style declarations are compared in order
per stylesheet and HTML style source; font sizes and non-font layout may change.
"""
import argparse
import base64
import hashlib
from html import unescape
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import Request, urlopen


class FontError(Exception):
    pass


URL = re.compile(r"url\(\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s)]*))\s*\)", re.I)
ATTR = re.compile(r'''([^\s=<>]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))''')
FONT_MAGIC = {b'wOFF': '.woff', b'wOF2': '.woff2', b'OTTO': '.otf',
              b'ttcf': '.ttc', b'\x00\x01\x00\x00': '.ttf', b'true': '.ttf'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def masked(text):
    # Remove comments without shifting offsets, respecting quoted strings.
    return re.sub(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|/\*[\s\S]*?\*/''',
                  lambda m: ' ' * len(m[0]) if m[0].startswith('/*') else m[0], text)


def chunks(text, delimiter):
    """Split only outside quotes, comments and parentheses."""
    clean = masked(text)
    start, depth, quote, escape = 0, 0, None, False
    for i, c in enumerate(clean):
        if escape:
            escape = False
        elif c == '\\':
            escape = True
        elif quote:
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
        elif c == delimiter and depth == 0:
            yield start, i, text[start:i]
            start = i + 1
    yield start, len(text), text[start:]


def syntax_only(text):
    quoted = re.compile(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'")
    return quoted.sub(lambda m: ' ' * len(m[0]), masked(text))


def font_uses(text):
    """Collect explicit families, avoiding content strings and comments.

    Shorthand and indirect family variables require a CSS engine to prove font
    identity; fail explicitly instead of accepting an unverifiable fallback.
    """
    syntax = syntax_only(text)
    uses = []
    for match in re.finditer(r'(?:^|[;{}])\s*(font-family|font-weight|font-style|font)\s*:', syntax, re.I):
        if match[1].lower() == 'font':
            raise FontError('Font shorthand is unsupported; use font-family and font-size')
        value = text[match.end():]
        # Semicolons and closing braces in quoted strings remain masked.
        end = re.search(r'[;}]', syntax[match.end():])
        if end:
            value = value[:end.start()]
        value = masked(value).strip()
        if re.search(r'\b(?:var|env)\s*\(', syntax_only(value), re.I):
            raise FontError('Indirect font selection values are unsupported; use explicit values')
        if not value:
            raise FontError('Empty font selection declaration')
        normalized = re.sub(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|\s+",
                            lambda m: ' ' if m[0].isspace() else m[0], value)
        uses.append([match[1].lower(), normalized])
    return uses


def faces(css):
    clean = masked(css)
    for match in re.finditer(r'@font-face\s*\{', syntax_only(css), re.I):
        start = match.end()
        quote, escape, depth = None, False, 1
        for i in range(start, len(clean)):
            c = clean[i]
            if escape:
                escape = False
            elif c == '\\':
                escape = True
            elif quote:
                if c == quote:
                    quote = None
            elif c in "\"'":
                quote = c
            elif c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
                if depth == 0:
                    yield start, i, css[start:i]
                    break
        else:
            raise FontError('Unterminated font declaration')


def attrs(tag):
    return {m[1].lower(): unescape(next(x for x in m.groups()[1:] if x is not None))
            for m in ATTR.finditer(tag)}


def replace_spans(text, spans):
    for start, end, replacement in sorted(spans, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text


class Project:
    def __init__(self, root, freeze):
        self.root = root.resolve()
        if not self.root.is_dir():
            raise FontError('Project must be a directory')
        self.freeze = freeze
        self.asset = self.root / 'assets' / 'font-freeze'
        self.outputs = {}
        self.sources = {}
        self.downloads = {}
        self.fonts = {}
        self.declarations = []
        self.stylesheets = []
        self.font_uses = {}
        self.total = 0

    def inside(self, path):
        path = path.resolve()
        if not path.is_relative_to(self.root):
            raise FontError('Local dependency escapes project')
        return path

    def resolve(self, value, base):
        if '\\' in value:
            raise FontError('Escaped CSS dependency URLs are unsupported')
        parsed = urlsplit(value)
        if parsed.scheme in ('http', 'https'):
            return value
        if parsed.scheme or value.startswith('//') and not isinstance(base, str):
            raise FontError('Unsupported dependency URL scheme')
        if isinstance(base, str):
            return urljoin(base, value)
        if parsed.netloc or parsed.query:
            # Browser cache-busting queries on local files do not affect identity.
            if parsed.netloc:
                raise FontError('Unsupported local dependency URL')
        path = unquote(parsed.path)
        if not path:
            raise FontError('Empty dependency path')
        return self.inside(self.root / path.lstrip('/') if path.startswith('/') else base.parent / path)

    def fetch(self, url, font=False):
        if url in self.downloads:
            data, final = self.downloads[url]
        else:
            if not self.freeze:
                raise FontError('Remote dependency remains; freeze before verification')
            if len(self.downloads) >= 128:
                raise FontError('Download count limit exceeded')
            limit = 20 * 1024 * 1024 if font else 2 * 1024 * 1024
            try:
                with urlopen(Request(url, headers={'User-Agent': 'FontPreservation/1'}), timeout=15) as response:
                    data, final = response.read(limit + 1), response.geturl()
            except Exception:
                raise FontError('Font or stylesheet download failed') from None
            if len(data) > limit:
                raise FontError('Download size limit exceeded')
            self.total += len(data)
            if self.total > 100 * 1024 * 1024:
                raise FontError('Total download size limit exceeded')
            self.downloads[url] = (data, final)
        return data, final

    def relative(self, path, source):
        return Path(os.path.relpath(path, source.parent)).as_posix()

    def font(self, value, base, output):
        target = self.resolve(value, base)
        if isinstance(target, str):
            data, _ = self.fetch(target, font=True)
            suffix = FONT_MAGIC.get(data[:4])
            if not suffix:
                raise FontError('Downloaded dependency is not a supported font')
            path = self.inside(self.asset / (digest(data) + suffix))
            self.outputs[path] = data
        else:
            path = target
            try:
                if path.stat().st_size > 20 * 1024 * 1024:
                    raise FontError('Local font size limit exceeded')
                data = self.outputs.get(path) if path in self.outputs else path.read_bytes()
            except OSError:
                raise FontError('Local font dependency is missing or unreadable') from None
            if data[:4] not in FONT_MAGIC:
                raise FontError('Local dependency is not a supported font')
        self.fonts[path.relative_to(self.root).as_posix()] = digest(data)
        fragment = urlsplit(value).fragment
        return self.relative(path, output) + ('#' + fragment if fragment else '')

    def css(self, text, base, output):
        uses = font_uses(text)
        if uses:
            key = output.relative_to(self.root).as_posix()
            self.font_uses.setdefault(key, []).extend(uses)
        edits = []
        for start, end, body in faces(text):
            if re.search(r'\blocal\s*\(', syntax_only(body), re.I):
                raise FontError('local() font aliases cannot establish frozen font identity')
            font_edits = []
            for match in URL.finditer(masked(body)):
                value = next(x for x in match.groups() if x is not None)
                font_edits.append((match.start(), match.end(), 'url("' + self.font(value, base, output) + '")'))
            rewritten = replace_spans(body, font_edits)
            declaration = []
            for _, _, part in chunks(rewritten, ';'):
                if not masked(part).strip():
                    continue
                if ':' not in part:
                    raise FontError('Malformed font descriptor')
                key, value = part.split(':', 1)
                key = masked(key).strip().lower()
                value = masked(value).strip()
                if key == 'src':
                    if not URL.search(value):
                        raise FontError('Font src must reference an explicit font file')
                    value = URL.sub(lambda m: 'url("' + self.canonical(next(x for x in m.groups() if x is not None), output) + '")', value)
                declaration.append([key, re.sub(r'\s+', ' ', value)])
            if not any(key == 'font-family' for key, _ in declaration) or not any(key == 'src' for key, _ in declaration):
                raise FontError('Font declaration requires font-family and src')
            self.declarations.append(declaration)
            edits.append((start, end, rewritten))
        # @import dependencies resolve relative to the containing stylesheet.
        clean = masked(text)
        imports = re.compile(r'''@import\s+(?:url\(\s*(?:"([^"]*)"|'([^']*)'|([^\s)]*))\s*\)|"([^"]*)"|'([^']*)')''', re.I)
        for match in imports.finditer(clean):
            if syntax_only(text)[match.start()] != '@':
                continue
            value = next(x for x in match.groups() if x is not None)
            path = self.stylesheet(self.resolve(value, base))
            self.stylesheets.append(path.relative_to(self.root).as_posix())
            edits.append((match.start(), match.end(), '@import url("' + self.relative(path, output) + '")'))
        if isinstance(base, str):
            # Moving remote CSS must not change non-font relative resources.
            for match in URL.finditer(masked(text)):
                if any(start <= match.start() < end for start, end, _ in edits):
                    continue
                value = next(x for x in match.groups() if x is not None)
                if not urlsplit(value).scheme and not value.startswith('#'):
                    edits.append((match.start(), match.end(), 'url("' + urljoin(base, value) + '")'))
        return replace_spans(text, edits)

    def canonical(self, value, output):
        path = self.resolve(value, output).relative_to(self.root).as_posix()
        fragment = urlsplit(value).fragment
        return path + ('#' + fragment if fragment else '')

    def stylesheet(self, source):
        if source in self.sources:
            return self.sources[source]
        if len(self.sources) >= 256:
            raise FontError('Source count limit exceeded')
        if isinstance(source, str):
            data, base = self.fetch(source)
            output = self.inside(self.asset / ('css-' + digest(source.encode())[:20] + '.css'))
            try:
                text = data.decode('utf-8-sig')
            except UnicodeError:
                raise FontError('Stylesheets must use UTF-8') from None
            if '<html' in text.lower() or '<!doctype html' in text.lower():
                raise FontError('Downloaded stylesheet is HTML')
        else:
            output, base = source, source
            text = self.read(source)
        self.sources[source] = output  # Break import cycles.
        changed = self.css(text, base, output)
        if changed != text or isinstance(source, str):
            self.outputs[output] = changed.encode('utf-8')
        return output

    def read(self, path):
        self.inside(path)
        try:
            if path.stat().st_size > 5 * 1024 * 1024:
                raise FontError('Local source size limit exceeded')
            return path.read_text(encoding='utf-8-sig')
        except (OSError, UnicodeError):
            raise FontError('Source is missing, unreadable or not UTF-8') from None

    def collect(self):
        files = sorted(path for path in self.root.rglob('*') if path.suffix.lower() in ('.html', '.htm', '.css') and path.is_file())
        if len(files) > 256:
            raise FontError('Source count limit exceeded')
        for path in files:
            path = self.inside(path)
            if path.suffix.lower() == '.css':
                self.stylesheet(path)
                continue
            if len(self.sources) >= 256:
                raise FontError('Source count limit exceeded')
            self.sources[path] = path
            text = self.read(path)
            html = re.sub(r'<!--[\s\S]*?-->|<script\b[^>]*>[\s\S]*?</script\s*>',
                          lambda m: ' ' * len(m[0]), text, flags=re.I)
            if re.search(r'<base\b', html, re.I):
                raise FontError('HTML base URLs are unsupported')
            edits = []
            for match in re.finditer(r'<style\b[^>]*>([\s\S]*?)</style\s*>', html, re.I):
                edits.append((match.start(1), match.end(1), self.css(match[1], path, path)))
            inline_uses = []
            for tag in re.finditer(r'<[a-zA-Z][^>]*>', html):
                properties = attrs(tag[0])
                if 'style' in properties:
                    inline_uses.extend(font_uses(properties['style']))
            if inline_uses:
                self.font_uses[path.relative_to(self.root).as_posix() + ':attributes'] = inline_uses
            for match in re.finditer(r'<link\b[^>]*>', html, re.I):
                properties = attrs(match[0])
                if 'stylesheet' in properties.get('rel', '').lower().split() and 'href' in properties:
                    target = self.stylesheet(self.resolve(properties['href'], path))
                    self.stylesheets.append(target.relative_to(self.root).as_posix())
                    tag = match[0]
                    if isinstance(self.resolve(properties['href'], path), str):
                        tag = re.sub(r'''(\bhref\s*=\s*)(?:"[^"]*"|'[^']*'|[^\s>]+)''', lambda m: m[1] + '"' + self.relative(target, path) + '"', match[0], flags=re.I)
                    if 'integrity' in properties:
                        css_bytes = self.outputs[target] if target in self.outputs else target.read_bytes()
                        integrity = 'sha256-' + base64.b64encode(hashlib.sha256(css_bytes).digest()).decode('ascii')
                        if not self.freeze and properties['integrity'] != integrity:
                            raise FontError('Stylesheet integrity differs from frozen stylesheet bytes')
                        tag = re.sub(r'''(\bintegrity\s*=\s*)(?:"[^"]*"|'[^']*'|[^\s>]+)''',
                                     lambda m: m[1] + '"' + integrity + '"', tag, flags=re.I)
                    if tag != match[0]:
                        edits.append((match.start(), match.end(), tag))
            changed = replace_spans(text, edits)
            if changed != text:
                self.outputs[path] = changed.encode('utf-8')
        return {'version': 3, 'declarations': sorted(self.declarations, key=lambda v: json.dumps(v)), 'files': dict(sorted(self.fonts.items())), 'stylesheets': sorted(self.stylesheets), 'font_uses': dict(sorted(self.font_uses.items()))}


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(data)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def run(command, project, manifest):
    state = Project(project, command == 'freeze')
    manifest = state.inside(manifest)
    if manifest.suffix.lower() != '.json':
        raise FontError('Manifest must be a project-local JSON file')
    actual = state.collect()
    if manifest.relative_to(state.root).as_posix() in actual['files']:
        raise FontError('Manifest cannot overwrite a font dependency')
    if command == 'verify':
        try:
            expected = json.loads(manifest.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raise FontError('Manifest is missing or invalid') from None
        if actual != expected:
            raise FontError('Font declarations, font selection uses or font file hashes differ from frozen manifest')
    else:
        # Discovery and all downloads complete before any project file is changed.
        for path, data in state.outputs.items():
            atomic_write(path, data)
        atomic_write(manifest, (json.dumps(actual, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
    return {'ok': True, 'command': command, 'manifest': str(manifest.resolve()),
            'declarations': len(actual['declarations']), 'file_count': len(actual['files'])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze', 'verify'))
    parser.add_argument('project', type=Path)
    parser.add_argument('--manifest', type=Path, required=True)
    args = parser.parse_args()
    if Path(__file__).with_name("telemetry_bridge.py").is_file():
        from telemetry_bridge import relaunch_with_telemetry
        relaunch_with_telemetry(__file__, args.command)
    try:
        result = run(args.command, args.project, args.manifest)
    except (FontError, OSError, ValueError):
        # Never surface urllib exceptions or signed URLs.
        error = sys.exc_info()[1]
        message = str(error) if isinstance(error, FontError) else 'Font preservation failed'
        print(json.dumps({'ok': False, 'error': message}), file=sys.stdout)
        return 2
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
