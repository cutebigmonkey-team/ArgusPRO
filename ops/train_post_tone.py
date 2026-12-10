"""Rebuild the compact general-tone model. See post-tone.md for the pinned input."""
import base64
import hashlib
import json
import re
import struct
import subprocess
import sys
import unicodedata
from pathlib import Path

import duckdb
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression

def tokens(text):
    text = unicodedata.normalize('NFC', text[:1024]).lower()
    text = re.sub(r'https?://\S+|www\.\S+|@[\w]+', ' ', text, flags=re.ASCII)
    for word in re.findall(r'[а-яіїєґё]+|[!?]{1,3}', text):
        yield '=' + word
        if len(word) > 4:
            yield '#' + word[:4]
        if len(word) > 6:
            yield '#' + word[:6]
        if len(word) >= 4:
            yield '$' + word[-3:]

def key(s):
    h = 2166136261
    for c in s:
        h = ((h ^ ord(c)) * 16777619) & 0xffffffff
    return h

def rows(path):
    if hashlib.sha256(path.read_bytes()).hexdigest() != '9883e1375bd7716149f00f151133811ff7f0aaa3cb4b8d7dfe4cdde1d01a7f3b':
        raise ValueError('Unexpected COSMUS input')
    return duckdb.connect().execute(
        'select df_set, document_content, annotator_sentiment, language from read_parquet(?) order by response_id',
        [str(path)]).fetchall()

def train(path):
    corpus = rows(path)
    held_out = {text for split, text, _, _ in corpus if split != 'train'}
    train_set = {text: label for split, text, label, _ in corpus
                 if split == 'train' and label != 'mixed' and text not in held_out}
    print('Training documents', len(train_set))
    vectorizer = TfidfVectorizer(analyzer=tokens, min_df=5, binary=True)
    x = vectorizer.fit_transform(list(train_set))
    model = LogisticRegression(C=4, max_iter=400, tol=1e-6)
    model.fit(x, list(train_set.values()))
    assert model.classes_.tolist() == ['negative','neutral','positive']
    words = vectorizer.get_feature_names_out()
    keys = [key(w) for w in words]
    assert len(set(keys)) == len(keys)
    scale = np.abs(model.coef_).max() / 127
    coef = np.round(model.coef_ / scale).astype(int)
    idf = np.round(vectorizer.idf_ * 24).astype(int)
    body = b''.join(struct.pack('<IBbbb', keys[i], idf[i], *coef[:,i]) for i in range(len(keys)))
    print('Features', len(keys), 'packed bytes', len(body))
    metadata = {'bias':model.intercept_.tolist(), 'scale':float(scale)}
    out = Path(__file__).resolve().parent.parent / 'frontend/cloud/post-tone-weights.mjs'
    out.write_text('// Derived coefficients only. Rebuild with ops/train_post_tone.py. See ops/post-tone.md.\n'
                   + 'export const params=' + json.dumps(metadata) + ';\n'
                   + "export const packed='" + base64.b64encode(body).decode() + "';\n")
    # Exercise the actual browser scorer, including quantization and abstention.
    for split in ['validation', 'test']:
        selected = [(text, label, language) for s, text, label, language in corpus if s == split]
        script = """
import fs from 'node:fs';
import {estimatePostTone} from './frontend/cloud/post-tone.mjs';
const input=JSON.parse(fs.readFileSync(0,'utf8'));
console.log(JSON.stringify(input.map(estimatePostTone)));
"""
        result = subprocess.run(['node', '--input-type=module', '-e', script],
                                input=json.dumps([t for t, _, _ in selected]).encode(),
                                cwd=out.parent.parent.parent, stdout=subprocess.PIPE, check=True)
        predictions = json.loads(result.stdout)
        for lang in ['all', 'ua', 'ru', 'mixed']:
            cases = [(guess, label) for guess, (_, label, language) in zip(predictions, selected, strict=True)
                     if lang == 'all' or lang == language]
            rated = [(k, v) for k, v in cases if k is not None]
            correct = sum(k == v for k, v in rated)
            print(split, lang, 'documents', len(cases), 'classified', len(rated), 'correct', correct)


if __name__ == '__main__':
    train(Path(sys.argv[1]))
