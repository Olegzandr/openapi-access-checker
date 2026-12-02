"""Учебный журнал занятости двух переговорных с одним слотом на комнату."""

from flask import Flask, jsonify, request


def create_rooms_app():
    app = Flask(__name__, static_folder=None)
    rooms = {7: "Ладога", 8: "Нева"}
    bookings = {501: 7}

    @app.before_request
    def require_test_role():
        if request.environ.get("rooms.role") not in {"booker", "viewer"}:
            return jsonify(error="unknown_test_role"), 403

    @app.get("/rooms/<int:room_id>")
    def room_details(room_id):
        if room_id not in rooms:
            return jsonify(error="room_not_found"), 404
        return jsonify(id=room_id, name=rooms[room_id], occupied=room_id in bookings.values())

    @app.post("/rooms/<int:room_id>/bookings")
    def reserve_room(room_id):
        if request.environ["rooms.role"] != "booker":
            return jsonify(error="forbidden"), 403
        if room_id not in rooms:
            return jsonify(error="room_not_found"), 404
        if room_id in bookings.values():
            return jsonify(error="already_booked"), 409
        booking_id = max(bookings, default=500) + 1
        bookings[booking_id] = room_id
        return jsonify(id=booking_id, room=room_id), 201

    @app.delete("/bookings/<int:booking_id>")
    def cancel_booking(booking_id):
        if request.environ["rooms.role"] != "booker":
            return jsonify(error="forbidden"), 403
        if booking_id not in bookings:
            return jsonify(error="booking_not_found"), 404
        del bookings[booking_id]
        return "", 204

    return app
