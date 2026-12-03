import importlib.util
from pathlib import Path
import unittest
spec=importlib.util.spec_from_file_location('revision',Path(__file__).parents[1]/'scripts/revision.py')
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)

class RevisionTests(unittest.TestCase):
    def test_shared_interior(self):
        old='Old opening. A long shared explanation stays exactly as written. Old ending.'
        new='New opening. A long shared explanation stays exactly as written. New ending.'
        p=r.compare(old,new)
        self.assertEqual(len(p['edits']),2)
        self.assertTrue(all('shared explanation' not in op['old'] for op in p['edits']))
    def test_heading_separate(self):
        p=r.compare('# Removed heading\n\nShared paragraph with old ending.', 'Shared paragraph with new ending.')
        self.assertEqual(len(p['edits']),2)
        self.assertEqual(p['edits'][0]['new'],'')
        self.assertNotIn('Shared paragraph',p['edits'][0]['old'])
    def test_phrase_not_character_confetti(self):
        p=r.compare('We use the older solution today.', 'We use a newer approach today.')
        self.assertEqual(len(p['edits']),1)
        self.assertEqual(p['edits'][0]['old'],'the older solution')
        self.assertEqual(p['edits'][0]['new'],'a newer approach')
    def test_move(self):
        p=r.compare('Alpha paragraph.\n\nBeta paragraph.\n\nGamma paragraph.', 'Beta paragraph.\n\nAlpha paragraph.\n\nGamma paragraph.')
        self.assertEqual(len(p['moves']),1)
    def test_native_paragraph_move_separate_from_phrase(self):
        a='Borrowers return tools after a week.\nKeep this paragraph unchanged.\nRecord what people learned.\nEnd.\n'
        b='Borrowers return tools within two weeks.\nRecord what people learned.\nKeep this paragraph unchanged.\nEnd.\n'
        p=r.compare(a,b,paragraph_mode='native-lines')
        self.assertEqual(len(p['edits']),3)
        self.assertEqual(p['edits'][0]['old'],'after a week')
        self.assertEqual(len(p['moves']),1)
        self.assertTrue(all(not (op['old'] and op['new'] and '\n' in op['old']) for op in p['edits']))
    def test_heading_deletion_with_shifted_changed_paragraphs(self):
        a='Heading to remove\nWorkshop shared sentence. Old cost.\nLibrary shared sentence. Old loan.\nStable paragraph.\nMoved paragraph.\nEnd.\n'
        b='Workshop shared sentence. New cost.\nLibrary shared sentence. New loan.\nMoved paragraph.\nStable paragraph.\nEnd.\n'
        p=r.compare(a,b,paragraph_mode='native-lines')
        self.assertTrue(all('shared sentence' not in op['old'] for op in p['edits']))
        self.assertEqual(len(p['moves']),1)
    def test_human_edit_refused(self):
        p=r.compare('A source.','A revision.')
        with self.assertRaisesRegex(ValueError,'Source changed'):r.validate(p,'A human edit.')
    def test_unicode_and_endpoints(self):
        for a,b in [('', 'New'),('Gone',''),('😀 café remains.','😀 café stays.'),('a\nb\n','a\nc\n'),('same','same')]:
            r.validate(r.compare(a,b),a)
    def test_overlap_refused(self):
        p=r.compare('Old beginning. Shared interior sentence. Old end.','New beginning. Shared interior sentence. New end.')
        p['edits'][1]['start']=0
        with self.assertRaises(ValueError):r.validate(p)
    def test_markup(self):
        p=r.compare('A red balloon.','A blue balloon.')
        self.assertEqual(r.markup(p,'Reviewer'),'A {author="Reviewer"~~red~>blue~~} balloon.')
    def test_markup_ambiguity(self):
        for text in ['{author="Human">>note<<}','{++x++}','unsafe ~> syntax']:
            with self.assertRaises(ValueError):r.markup(r.compare(text,text+' more'),'Reviewer')
    def test_tampering_refused(self):
        p=r.compare('old','new');p['target']='else'
        with self.assertRaises(ValueError):r.validate(p)

if __name__=='__main__':unittest.main()
