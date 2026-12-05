"""Independent verifier checks for reviewed exceptions and reason precedence."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import from_origin

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools/screening'))
from verify_reviewed_pilot import soil_membership, states_from_bits, exact_native_grid


class ReviewedVerificationContracts(unittest.TestCase):
    def test_soil_components_use_positive_shares_and_mixed_exception(self):
        frame = pd.DataFrame({'CLI1':['1','5','O','0','7','W'], 'PERCENT1':[60,70,100,100,100,100],
                              'CLI2':['3','3','1','1','1','1'], 'PERCENT2':[40,30,0,0,0,0],
                              'CLI3':['0']*6,'PERCENT3':[0]*6})
        result = soil_membership(frame)
        np.testing.assert_array_equal(result['excluded'],[True,False,False,False,False,False])
        np.testing.assert_array_equal(result['mixed'],[False,True,False,False,False,False])
        np.testing.assert_array_equal(result['organic'],[False,False,True,False,False,False])
        np.testing.assert_array_equal(result['missing'],[False,False,False,True,False,False])
        np.testing.assert_array_equal(result['water'],[False,False,False,False,False,True])

    def test_exclusion_overrides_uncertainty_and_flags_do_not_bar(self):
        exclusions = np.array([1,1,0,0,0],dtype='uint64')
        reviews = np.array([0,8,8,1,0],dtype='uint64')
        np.testing.assert_array_equal(states_from_bits(exclusions,reviews,3),[1,1,2,3,3])

    def test_native_comparison_uses_containing_pixel_not_interpolation(self):
        with TemporaryDirectory(prefix='rez-native-verifier-') as directory:
            source = Path(directory)/'source.tif'
            with rasterio.open(source,'w',driver='GTiff',height=2,width=2,count=1,dtype='uint8',
                               crs='EPSG:26917',transform=from_origin(520000,4905000,40,40)) as ds:
                ds.write(np.array([[1,2],[3,1]],dtype='uint8'),1)
            actual = exact_native_grid(source,((4,4),from_origin(520000,4905000,20,20),'EPSG:26917'))
            expected = np.repeat(np.repeat(np.array([[1,2],[3,1]]),2,axis=0),2,axis=1)
            np.testing.assert_array_equal(actual,expected)


if __name__ == '__main__':
    unittest.main()
