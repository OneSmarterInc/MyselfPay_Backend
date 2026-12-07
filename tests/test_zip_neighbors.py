import unittest
import core
from zip_neighbors import center_zips, zip_rank
from search_results import apply_filters


def entry(zip_code, price=300,state='OH'):
    text=f'MRI starts at ${price}'
    return {'name':zip_code or 'No ZIP','booking_id':zip_code or 'no-zip','states':state,'zip_codes':zip_code,
            'mri':text,'locations':[],'main_data_values':{'center_zip':zip_code,'center_price':text}}


class ZipNeighborTests(unittest.TestCase):
    def search(self,zip_code,entries,origin=None,**filters):
        search=core.clean_search({'location':zip_code,**filters})
        result={'search':search,'resolved_location':origin,'location_suggestions':[],'offers':[],
                'location_notice':'We could not find that place.'}
        return apply_filters(result,'unused',statewide=True,informational_body=True,
                             catalog_data={'entries':entries,'offers':[]})

    def test_unrecognized_zip_still_returns_indexed_neighboring_zips_in_order(self):
        result=self.search('45945',[entry('45943'),entry('45947'),entry('45944'),entry('45946'),entry('')])
        self.assertEqual([e['zip_codes'] for e in result['nearby_unpriced']],['45946','45944','45947','45943'])
        self.assertEqual(result['resolved_location']['kind'],'zip-neighbor')
        self.assertNotIn('latitude',result['resolved_location'])
        self.assertNotIn('could not find',result['location_notice'])

    def test_exact_zip_first_then_alternating_higher_and_lower(self):
        result=self.search('44122',[entry(z) for z in ['44120','44124','44121','44123','44122']],
                           origin={'kind':'state','state':'OH'})
        self.assertEqual([e['zip_codes'] for e in result['nearby_unpriced']],['44122','44123','44121','44124','44120'])

    def test_budget_and_known_state_boundary_still_apply(self):
        result=self.search('44122',[entry('44123',700),entry('44121',450),entry('44122',300,'CA')],
                           origin={'kind':'state','state':'OH'},budget=500)
        self.assertEqual([e['zip_codes'] for e in result['nearby_unpriced']],['44121'])

    def test_non_zip_unknown_location_does_not_get_zip_fallback(self):
        result=self.search('Unknown town',[entry('44123')])
        self.assertIsNone(result['resolved_location'])
        self.assertEqual(result['offers'],[])

    def test_multiple_stored_zips_and_leading_zero_are_supported(self):
        listing=entry('01002; 01004')
        self.assertEqual(center_zips(listing),{'01002','01004'})
        self.assertEqual(zip_rank(listing,'01003'),1)
        self.assertEqual(center_zips({'name':'Street number is not ZIP','address':'44122 Main Street'}),set())
