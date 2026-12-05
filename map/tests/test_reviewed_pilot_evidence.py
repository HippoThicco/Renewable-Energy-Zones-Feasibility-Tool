"""Acceptance cases for source semantics, separate from classifier precedence."""
import sys
from pathlib import Path
import unittest
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'tools/screening'))
from run_reviewed_pilot import soil_predicates


class SoilEvidenceTests(unittest.TestCase):
    def classify(self, components):
        rows=[]
        for values in components:
            row={}
            for i,(value,pct) in enumerate(values + [(None,0)]*(3-len(values)),1):
                row['CLI'+str(i)] = value; row['PERCENT'+str(i)] = pct
            rows.append(row)
        return {k:v.tolist() for k,v in soil_predicates(pd.DataFrame(rows)).items()}

    def test_mixed_exception_only_when_low_and_high_positive(self):
        got=self.classify([[('1',60),('3',40)],[('5',70),('3',30)],[('3',100),('7',0)], [('3',60),('O',40)]])
        self.assertEqual(got['excluded'],[True,False,True,True])
        self.assertEqual(got['mixed'],[False,True,False,False])

    def test_organic_missing_and_water_are_distinct(self):
        got=self.classify([[('O',100)],[('0',100)],[('W',100)],[('7',100)]])
        self.assertEqual(got['organic'],[True,False,False,False])
        self.assertEqual(got['missing'],[False,True,False,False])
        self.assertEqual(got['water'],[False,False,True,False])
        self.assertEqual(got['excluded'],[False]*4)

    def test_schema_failure_cannot_silently_pass(self):
        with self.assertRaises(ValueError):
            soil_predicates(pd.DataFrame({'CLASS1':['2']}))


if __name__ == '__main__': unittest.main()
