REGISTER_PAYLOAD = {
    "email": "user@example.com",
    "username": "exampleuser",
    "first_name": "Example",
    "last_name": "User",
    "password": "password123456",
}


def register(client):
    response = client.post("/users", json=REGISTER_PAYLOAD)
    assert response.status_code == 201
    return response.get_json()["tokens"]
