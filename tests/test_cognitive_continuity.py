import pytest
from memory_server.cognitive_continuity import charter, digest, validate_passport

def test_charter_authority():
    assert any(x["id"] == "authority" for x in charter())

def test_passport_tamper():
    p = {"schema":"cogcontinuum/passport/1","assets":[]}
    b = {"payload":p,"digest":digest(p)}
    assert validate_passport(b)["valid"]
    p["assets"].append({})
    with pytest.raises(ValueError):
        validate_passport(b)
