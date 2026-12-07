import unittest
import core, chat_questions
from search_results import apply_filters


def listing(key, state, text):
    return dict(name=key,booking_id=key,states=state,locations=[],mri=text,ct='',other='',
                main_data_values={'center_price':text})


class QuickSearchDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.entries=[listing('Ohio budget','OH','MRI starts at $450'),
                      listing('Ohio above budget','OH','MRI starts at $700'),
                      listing('Hawaii unknown','HI','MRI starts at $500'),
                      listing('Hawaii without','HI','MRI starts at $550\nMRI brain $550 without contrast'),
                      listing('Hawaii with only','HI','MRI starts at $500\nMRI brain $500 with contrast'),
                      listing('Hawaii combined only','HI','MRI starts at $500\nMRI brain $500 with and without contrast')]

    def run_question(self,label):
        search=core.clean_search(chat_questions.preset_search(label))
        origin={'kind':'state','state':'HI' if 'Hilo' in label else 'OH'}
        result=apply_filters({'search':search,'resolved_location':origin},'unused',
            statewide=True,allow_unconfirmed_directory=True,
            catalog_data={'entries':self.entries,'offers':[]})
        return chat_questions.answer(result,label)

    def test_all_three_questions_use_their_own_state_service_and_budget(self):
        expected=[{'Ohio budget'},{'Hawaii unknown','Hawaii without'},{'Ohio budget','Ohio above budget'}]
        for label,names in zip(chat_questions.QUESTIONS,expected):
            with self.subTest(question=label):
                result=self.run_question(label)
                self.assertEqual({e['name'] for e in result['nearby_unpriced']},names)
                for field,value in chat_questions.QUESTIONS[label]['search'].items():
                    self.assertEqual(result['search'][field],value)
                self.assertIn('may be unconfirmed',result['reply'])
                self.assertNotIn('No matching listings',result['reply'])

    def test_unknown_contrast_is_not_falsely_claimed_as_exact_without_contrast(self):
        result=self.run_question('Brain MRI without contrast near Hilo')
        self.assertTrue(result['unconfirmed_directory_options'])
        self.assertIn('Confirm your exact exam',result['reply'])
        self.assertNotIn('matching listing',result['reply'])

    def test_direct_search_keeps_strict_exam_and_protocol_filters(self):
        label='Brain MRI without contrast near Hilo'
        search=core.clean_search(chat_questions.preset_search(label))
        result=apply_filters({'search':search,'resolved_location':{'kind':'state','state':'HI'}},'unused',
            statewide=True,catalog_data={'entries':self.entries,'offers':[]})
        self.assertEqual({e['name'] for e in result['nearby_unpriced']},{'Hawaii without'})

    def test_empty_results_stay_empty_instead_of_changing_state_or_budget(self):
        self.entries=[listing('Too expensive','OH','MRI starts at $900')]
        result=self.run_question('Knee MRI near Cincinnati under $500')
        self.assertEqual(result['nearby_unpriced'],[])
        self.assertIn('No matching listings',result['reply'])
