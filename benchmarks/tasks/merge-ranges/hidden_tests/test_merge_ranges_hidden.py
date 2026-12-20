import pytest
from ranges import length, merge_ranges
@pytest.mark.parametrize(("a","b"),[([(5,8),(1,3),(3,4)],[(1,4),(5,8)]),([],[]),([(1,10),(2,3)],[(1,10)]),([(1,2),(3,4)],[(1,2),(3,4)]),([(4,5),(1,4)],[(1,5)]),([(1,1)],[(1,1)])])
def test_merge(a,b): assert [tuple(x) for x in merge_ranges(a)]==b
def test_input_kept():
    a=[(5,8),(1,3)]; merge_ranges(a); assert a==[(5,8),(1,3)]
def test_old(): assert length(1,4)==3
