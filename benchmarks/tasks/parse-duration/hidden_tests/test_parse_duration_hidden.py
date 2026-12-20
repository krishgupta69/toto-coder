import pytest
from times import minutes, parse_duration
@pytest.mark.parametrize(("t","s"),[("1h30m",5400),("45s",45),("2h5s",7205),("1h2m3s",3723),("10m",600),("0s",0)])
def test_ok(t,s): assert parse_duration(t)==s
@pytest.mark.parametrize("t",["","90","5m1h","1h1h","-5m","1h 30m","1.5h","h","5x","1h30"])
def test_bad(t):
    with pytest.raises(ValueError): parse_duration(t)
def test_old(): assert minutes(125)==2
