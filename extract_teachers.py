import sys
import zipfile
import re
from xml.etree import ElementTree as ET

xlsx_path = sys.argv[1]
out_teachers = sys.argv[2]
out_all = sys.argv[3]
out_ambig = sys.argv[4]
out_summary = sys.argv[5]

teacher_re = re.compile(r'[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\s+[А-ЯЁ]\.\s?[А-ЯЁ]\.')
single_initial_re = re.compile(r'[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\s+[А-ЯЁ]\.(?!\s?[А-ЯЁ]\.)')

def normalize(name):
    name = re.sub(r'\s+', ' ', name.strip())
    m = re.match(r'(.+?)\s+([А-ЯЁ])\.\s?([А-ЯЁ])\.', name)
    if m:
        return m.group(1) + ' ' + m.group(2) + '.' + m.group(3) + '.'
    return name

texts = []
zip_names = []
with zipfile.ZipFile(xlsx_path) as z:
    zip_names = z.namelist()
    for name in zip_names:
        if not name.endswith('.xml'):
            continue
        try:
            data = z.read(name)
        except Exception:
            continue
        try:
            root = ET.fromstring(data)
        except Exception:
            continue
        for el in root.iter():
            tag = el.tag.rsplit('}', 1)[-1]
            if tag == 't' and el.text:
                texts.append(el.text)

with open(out_all, 'w', encoding='utf-8') as f:
    for t in texts:
        f.write(t + '\n')

found = {}
ambiguous = set()
for t in texts:
    for m in teacher_re.finditer(t):
        n = normalize(m.group(0))
        found.setdefault(n.lower(), n)
    for m in single_initial_re.finditer(t):
        s = re.sub(r'\s+', ' ', m.group(0).strip())
        if s.lower() not in found:
            ambiguous.add(s)

teachers = sorted(found.values(), key=lambda x: x.lower())

with open(out_teachers, 'w', encoding='utf-8') as f:
    for t in teachers:
        f.write(t + '\n')

with open(out_ambig, 'w', encoding='utf-8') as f:
    for a in sorted(ambiguous, key=lambda x: x.lower()):
        f.write(a + '\n')

with open(out_summary, 'w', encoding='utf-8') as f:
    f.write('zip_entries: ' + ', '.join(zip_names) + '\n')
    f.write('texts: ' + str(len(texts)) + '\n')
    f.write('teachers: ' + str(len(teachers)) + '\n')
    for t in teachers:
        f.write(t + '\n')
    f.write('ambiguous: ' + str(len(ambiguous)) + '\n')
    for a in sorted(ambiguous, key=lambda x: x.lower()):
        f.write(a + '\n')
