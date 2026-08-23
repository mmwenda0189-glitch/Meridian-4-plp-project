import os
import json
import sqlite3
import uuid
from datetime import datetime
from flask import Flask, render_template, request, jsonify

app = Flask(__name__)

# Ensure database directory exists
os.makedirs('database', exist_ok=True)

DATABASE_PATH = 'database/solistice.db'

# --- Database Initialization ---
def init_database():
    conn = sqlite3.connect(DATABASE_PATH)
    cursor = conn.cursor()
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS attendees (
        id TEXT PRIMARY KEY, name TEXT, email TEXT, phone TEXT, 
        ticket_id TEXT, ticket_type TEXT, check_in_status INTEGER DEFAULT 0
    )''')
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS print_jobs (
        job_id TEXT PRIMARY KEY, attendee_id TEXT, ticket_id TEXT, 
        status TEXT DEFAULT 'PENDING', created_at TEXT, completed_at TEXT
    )''')
    
    conn.commit()
    conn.close()
    
    # Load initial attendees if table is empty
    conn = sqlite3.connect(DATABASE_PATH)
    cursor = conn.cursor()
    count = cursor.execute('SELECT COUNT(*) FROM attendees').fetchone()[0]
    if count == 0:
        try:
            with open('data/attendees.json', 'r') as f:
                attendees = json.load(f)
            for a in attendees:
                cursor.execute('INSERT INTO attendees VALUES (?, ?, ?, ?, ?, ?, 0)',
                    (a['id'], a['name'], a['email'], a['phone'], a['ticket_id'], a['ticket_type']))
            conn.commit()
        except Exception as e:
            print(f"Error loading attendees: {e}")
    conn.close()

init_database()

def get_db():
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn

# --- Routes ---
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/health')
def health():
    return jsonify({"status": "healthy"})

# Get all tickets
@app.route('/api/tickets', methods=['GET'])
def get_tickets():
    with open('data/tickets.json') as f:
        return jsonify(json.load(f))

# Get speakers
@app.route('/api/speakers', methods=['GET'])
def get_speakers():
    with open('data/speakers.json') as f:
        return jsonify(json.load(f))

# Get schedule
@app.route('/api/schedule', methods=['GET'])
def get_schedule():
    with open('data/schedule.json') as f:
        return jsonify(json.load(f))

# Register attendee
@app.route('/api/register', methods=['POST'])
def register():
    data = request.json
    attendee_id = f"ATT-{uuid.uuid4().hex[:6].upper()}"
    ticket_id = f"ST-{uuid.uuid4().hex[:6].upper()}"
    
    conn = get_db()
    conn.execute('INSERT INTO attendees VALUES (?, ?, ?, ?, ?, ?, 0)',
        (attendee_id, data['name'], data['email'], data['phone'], ticket_id, data['ticket_type']))
    conn.commit()
    conn.close()
    
    return jsonify({"attendee_id": attendee_id, "ticket_id": ticket_id}), 201

# Lookup attendee
@app.route('/api/attendees/lookup', methods=['POST'])
def lookup():
    data = request.json
    term = data.get('search_term', '')
    
    conn = get_db()
    attendee = conn.execute('SELECT * FROM attendees WHERE email=? OR phone=? OR ticket_id=?', 
                          (term, term, term)).fetchone()
    conn.close()
    
    if attendee:
        return jsonify(dict(attendee))
    return jsonify({"error": "Not found"}), 404

# --- Check-in & Webhook System (Asynchronous) ---
@app.route('/api/check-in', methods=['POST'])
def check_in():
    data = request.json
    ticket_id = data.get('ticket_id')
    
    conn = get_db()
    attendee = conn.execute('SELECT * FROM attendees WHERE ticket_id=?', (ticket_id,)).fetchone()
    
    if not attendee:
        conn.close()
        return jsonify({"error": "Attendee not found"}), 404
    
    # Check if already checked in
    if attendee['check_in_status'] == 1:
        conn.close()
        return jsonify({"error": "Already checked in"}), 409
    
    # Check for existing pending job
    pending = conn.execute('SELECT * FROM print_jobs WHERE attendee_id=? AND status="PENDING"', 
                         (attendee['id'],)).fetchone()
    if pending:
        conn.close()
        return jsonify({"error": "Badge already being processed", "job_id": pending['job_id']}), 409
    
    # Create print job
    job_id = f"JOB-{uuid.uuid4().hex[:6].upper()}"
    conn.execute('INSERT INTO print_jobs VALUES (?, ?, ?, "PENDING", ?, NULL)',
               (job_id, attendee['id'], ticket_id, datetime.now().isoformat()))
    conn.commit()
    conn.close()
    
    return jsonify({"job_id": job_id, "status": "PENDING", "attendee": dict(attendee)}), 202

@app.route('/api/print/status/<job_id>', methods=['GET'])
def print_status(job_id):
    conn = get_db()
    job = conn.execute('SELECT * FROM print_jobs WHERE job_id=?', (job_id,)).fetchone()
    conn.close()
    if job:
        return jsonify(dict(job))
    return jsonify({"error": "Not found"}), 404

@app.route('/api/webhook/print-complete', methods=['POST'])
def webhook():
    data = request.json
    job_id = data.get('job_id')
    attendee_id = data.get('attendee_id')
    status = data.get('status')
    
    conn = get_db()
    job = conn.execute('SELECT * FROM print_jobs WHERE job_id=?', (job_id,)).fetchone()
    
    if not job:
        conn.close()
        return jsonify({"error": "Job not found"}), 404
    
    # Idempotency: If already processed, return success
    if job['status'] == 'PRINTED':
        conn.close()
        return jsonify({"message": "Already processed"}), 200
    
    # Update job
    conn.execute('UPDATE print_jobs SET status=?, completed_at=? WHERE job_id=?',
               (status, datetime.now().isoformat(), job_id))
    
    # If printed, mark attendee as checked in
    if status == 'PRINTED':
        conn.execute('UPDATE attendees SET check_in_status=1 WHERE id=?', (attendee_id,))
    
    conn.commit()
    conn.close()
    return jsonify({"message": "Success"}), 200

if __name__ == '__main__':
    app.run(debug=True, port=5000)