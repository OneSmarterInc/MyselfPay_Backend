import unittest
import core
from search_results import apply_filters, directory_card_price


def entry(key, prices, state='OH'):
    return dict(name=key, booking_id=key, states=state, locations=[],
                mri=prices, ct=prices, other=prices,
                main_data_values={'center_price': prices})


class CardBudgetTests(unittest.TestCase):
    def search(self, entries, **filters):
        search=core.clean_search({'location':'Ohio','budget':600,**filters})
        result={'search':search,'resolved_location':{'kind':'state','state':'OH'},'location_suggestions':[]}
        return apply_filters(result,'unused',informational_body=True,statewide=True,
                             catalog_data={'entries':entries,'offers':[]})

    def test_highest_starting_price_not_lowest_or_detailed_exam_price(self):
        entries=[entry('under','MRI starts at $500\nCT starts at $300\nMRI knee $9,000 with contrast'),
                 entry('equal','MRI starts at $600'),entry('over','MRI starts at $600.01\nCT starts at $100'),
                 entry('missing','Quote required'),entry('wrong-state','MRI starts at $100','CA')]
        result=self.search(entries,body='yelbow')
        self.assertEqual({e['name'] for e in result['nearby_unpriced']},{'under','equal'})
        self.assertEqual(result['search']['body'],'yelbow')
        self.assertIn('highest price displayed',result['location_notice'])

    def test_selected_service_uses_only_the_prices_displayed_for_that_service(self):
        listing=entry('service','MRI starts at $900\nCT starts at $300')
        self.assertEqual(self.search([listing])['nearby_unpriced'],[])
        self.assertEqual(len(self.search([listing],mod='CT')['nearby_unpriced']),1)
        self.assertEqual(self.search([listing],mod='MRI')['nearby_unpriced'],[])

    def test_no_budget_retains_unpriced_listings(self):
        self.assertEqual(len(self.search([entry('missing','Quote required')],budget=0)['nearby_unpriced']),1)

    def test_detailed_prices_do_not_substitute_for_missing_card_summary(self):
        self.assertIsNone(directory_card_price(entry('details','MRI knee $100 with contrast')))
        self.assertEqual(directory_card_price(entry('comma','MRI starts at $1,200.50')),1200.5)

    def test_mapped_range_uses_the_displayed_upper_bound(self):
        e=entry('range','')
        offer={'id':'range','entry':e,'mod':'MRI','contrast':'unknown','type':'range','amount':100,'max':700}
        search=core.clean_search({'location':'National','budget':600})
        result=apply_filters({'search':search,'resolved_location':None},'unused',catalog_data={'entries':[],'offers':[offer]})
        self.assertEqual(result['offers'],[])
