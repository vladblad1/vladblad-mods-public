"""Text comparison and file integrity helpers."""
import hashlib
import re


def words(text):
    return re.findall(r'[а-яa-z0-9]+', text.lower().replace('ё', 'е'))


def file_hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()
