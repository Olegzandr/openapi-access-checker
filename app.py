"""Учебный сервис согласования заявок одной команды. Состояние хранится в памяти."""

from flask import Flask, g, jsonify, request


def owns_request(actor, owner):
    return actor is not None and actor == owner


def create_app(*, pause_approval=False):
    app = Flask(__name__, static_folder=None)
    records = {
        101: {"id": 101, "title": "Office paper", "status": "draft"},
        102: {"id": 102, "title": "Archive access", "status": "submitted"},
    }
    app.extensions["requests_store"] = records
    owners = {101: "anna", 102: "anna"}

    @app.before_request
    def select_test_identity():
        # Этот атрибут задаёт локальный WSGI-клиент. HTTP-заголовок его не создаёт.
        g.role = request.environ.get("practice.role")
        g.actor = request.environ.get("practice.user")
        if (g.role not in ("author", "reviewer", "observer")
                or (g.role == "author" and g.actor not in ("anna", "boris"))):
            return jsonify(error="test_identity_required"), 401, {
                "WWW-Authenticate": 'PracticeRole realm="requests"',
            }

    def read_title():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) != {"title"}:
            return None, (jsonify(error="invalid_payload"), 400)
        if not isinstance(data["title"], str) or not data["title"].strip():
            return None, (jsonify(error="invalid_title"), 422)
        return data["title"], None

    def fetch_in_state(request_id, required):
        record = records.get(request_id)
        if record is None:
            return None, (jsonify(error="not_found"), 404)
        if record["status"] != required:
            return None, (jsonify(error="invalid_state"), 409)
        return record, None

    @app.get("/requests")
    def list_requests():
        return jsonify(items=list(records.values()))

    @app.get("/requests/<int:request_id>")
    def get_request(request_id):
        if request_id not in records:
            return jsonify(error="not_found"), 404
        return jsonify(records[request_id])

    @app.post("/requests")
    def create_request():
        if g.role != "author":
            return jsonify(error="forbidden"), 403
        title, error = read_title()
        if error is not None:
            return error
        new_id = max(records, default=100) + 1
        records[new_id] = {"id": new_id, "title": title, "status": "draft"}
        owners[new_id] = g.actor
        return jsonify(records[new_id]), 201

    @app.patch("/requests/<int:request_id>")
    def update_draft(request_id):
        if g.role != "author":
            return jsonify(error="forbidden"), 403
        if request_id in records and not owns_request(g.actor, owners.get(request_id)):
            return jsonify(error="forbidden"), 403
        record, error = fetch_in_state(request_id, "draft")
        if error is not None:
            return error
        title, error = read_title()
        if error is not None:
            return error
        record["title"] = title
        return jsonify(record)

    @app.delete("/requests/<int:request_id>")
    def delete_draft(request_id):
        if g.role != "author":
            return jsonify(error="forbidden"), 403
        _, error = fetch_in_state(request_id, "draft")
        if error is not None:
            return error
        del records[request_id]
        del owners[request_id]
        return "", 204

    @app.post("/requests/<int:request_id>/submit")
    def submit_request(request_id):
        if g.role != "author":
            return jsonify(error="forbidden"), 403
        record, error = fetch_in_state(request_id, "draft")
        if error is not None:
            return error
        record["status"] = "submitted"
        return jsonify(record)

    @app.post("/requests/<int:request_id>/approve")
    def approve_request(request_id):
        if g.role != "reviewer" or pause_approval:
            return jsonify(error="forbidden"), 403
        record, error = fetch_in_state(request_id, "submitted")
        if error is not None:
            return error
        record["status"] = "approved"
        return jsonify(record)

    return app
