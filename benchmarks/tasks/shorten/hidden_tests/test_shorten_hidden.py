import pytest
from titles import shorten, title_case
@pytest.mark.parametrize(("t","n","r"),[("short",10,"short"),("exactly ten",11,"exactly ten"),("one two three four",12,"one two..."),("unbelievable",8,"unbel..."),("hello world",8,"hello..."),("",5,"")])
def test_shorten(t,n,r): assert shorten(t,n)==r
def test_limit():
    with pytest.raises(ValueError): shorten("hello world",3)
def test_never_longer():
    for n in range(4,20): assert len(shorten("the quick brown fox jumps",n))<=n
def test_old(): assert title_case("a bc")=="A Bc"
