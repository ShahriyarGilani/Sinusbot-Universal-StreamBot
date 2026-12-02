#!/usr/bin/env python3
"""Render a local SinusBot plugin with a local secret. Never print the secret."""
import argparse
import os
import re
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('--secret-file', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
output = args.output.resolve()
if output == root or root in output.parents:
    raise SystemExit('Refusing to write secret-bearing plugin inside source checkout')
secret = args.secret_file.read_text(encoding='ascii').strip()
if not re.fullmatch(r'[a-f0-9]{64}', secret):
    raise SystemExit('Invalid local secret')
source = (root / 'new/universal-streambot.js').read_text(encoding='utf-8')
if source.count('REDACTED_SECRET') != 1:
    raise SystemExit('Invalid template')
fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w', encoding='utf-8') as f:
    f.write(source.replace('REDACTED_SECRET', secret))
print('Local plugin rendered; set the required local service ownership before use.')
