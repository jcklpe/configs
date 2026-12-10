"""Build the local Xe Mono NF faces from the official Monaspace Nerd Fonts archive."""

import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from fontTools.ttLib import TTFont

FAMILY = 'Xe Mono NF'
SOURCE_FAMILY = 'Monaspace Xenon NF'
SOURCE_VERSION = '1.400'
SOURCE_SHA256 = '9b7f9505d977601d8819dfdb57fa4b49bdab61132b6d1131c2e8d092066edc5a'
STYLES = ('Regular', 'Medium', 'Italic', 'MediumItalic')
DEFAULT_FEATURES = ('calt', 'liga', *(f'ss{index:02d}' for index in range(1, 11)))


def build(source, output, style):
    font = TTFont(BytesIO(source), recalcTimestamp=False)
    features = {
        record.FeatureTag: record.Feature
        for record in font['GSUB'].table.FeatureList.FeatureRecord
        if record.FeatureTag in DEFAULT_FEATURES
    }
    assert set(features) == set(DEFAULT_FEATURES)

    # xterm's ligature detector reads calt. Keep the upstream GSUB order so shaping matches the explicitly enabled original.
    contextual = features['calt']
    contextual.LookupListIndex = sorted({index for feature in features.values() for index in feature.LookupListIndex})
    contextual.LookupCount = len(contextual.LookupListIndex)

    postscript_name = f'XeMonoNF-{style}'
    names = font['name']
    for record in names.names:
        value = record.toUnicode()
        if record.nameID == 5:
            value = f'Version {SOURCE_VERSION}; {FAMILY} 1'
        elif record.nameID in {1, 3, 4, 6, 16, 18, 19}:
            value = value.replace(SOURCE_FAMILY, FAMILY).replace('MonaspaceXenonNF-', 'XeMonoNF-')
        record.string = value

    description = f'Derived from {SOURCE_FAMILY} {SOURCE_VERSION}. All ten coding ligature sets, standard ligatures, and texture healing are enabled by default.'
    for platform, encoding, language in {(r.platformID, r.platEncID, r.langID) for r in names.names if r.nameID == 1}:
        names.setName(description, 10, platform, encoding, language)

    cff = font['CFF '].cff
    cff.fontNames[0] = postscript_name
    top_dict = cff.topDictIndex[0]
    top_dict.FullName = names.getDebugName(4)
    top_dict.FamilyName = names.getDebugName(1)
    top_dict.Notice = names.getDebugName(7)
    font.save(output / f'{postscript_name}.otf')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    if sha256(args.archive.read_bytes()).hexdigest() != SOURCE_SHA256:
        parser.error('The Monaspace Nerd Fonts 1.400 archive checksum did not match')
    args.output.mkdir(parents=True, exist_ok=True)
    with ZipFile(args.archive) as upstream:
        for style in STYLES:
            source = upstream.read(f'NerdFonts/Monaspace Xenon/MonaspaceXenonNF-{style}.otf')
            build(source, args.output, style)
