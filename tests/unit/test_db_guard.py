import pytest

from tests.db_guard import require_local_mongo


@pytest.mark.parametrize(
    "uri",
    ["mongodb://localhost:27017", "mongodb://127.0.0.1:27018/?directConnection=true"],
)
def test_local_servers_are_allowed(uri):
    require_local_mongo(uri)


@pytest.mark.parametrize(
    "uri",
    [
        None,
        "",
        "mongodb+srv://admin:hunter2@cluster0.abcde.mongodb.net",
        "mongodb://admin:hunter2@db.example.com:27017",
        "mongodb://localhost:27017,db.example.com:27017",
    ],
)
def test_other_servers_are_refused_without_leaking_credentials(uri):
    with pytest.raises(RuntimeError) as error:
        require_local_mongo(uri)
    assert "hunter2" not in str(error.value)
