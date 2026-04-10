"""
BigWin Color Prediction — Flask Backend
Railway + PostgreSQL ready
"""
import os, json, hashlib, secrets, time
from datetime import datetime
from functools import wraps
from flask import Flask, request, jsonify, render_template, send_from_directory
from flask_cors import CORS
import psycopg2
from psycopg2.extras import RealDictCursor
import bcrypt

app = Flask(__name__, static_folder='static', template_folder='templates')
CORS(app)
app.secret_key = os.environ.get('SECRET_KEY', secrets.token_hex(32))

# ─────────────────────────────────────────────────────────────
#  DATABASE CONNECTION
# ─────────────────────────────────────────────────────────────
DATABASE_URL = os.environ.get('DATABASE_URL')

def get_db():
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            balance NUMERIC(12,2) DEFAULT 0,
            mobile TEXT,
            referral_code TEXT UNIQUE,
            referred_by TEXT,
            wins INT DEFAULT 0,
            losses INT DEFAULT 0,
            total_bet NUMERIC(12,2) DEFAULT 0,
            total_won NUMERIC(12,2) DEFAULT 0,
            status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS bets (
            id SERIAL PRIMARY KEY,
            username TEXT NOT NULL,
            mode INT NOT NULL,
            period TEXT NOT NULL,
            choice TEXT NOT NULL,
            label TEXT NOT NULL,
            amount NUMERIC(12,2) NOT NULL,
            odds NUMERIC(6,2) NOT NULL,
            status TEXT DEFAULT 'pending',
            win_amt NUMERIC(12,2) DEFAULT 0,
            result_num INT,
            created_at TIMESTAMP DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS rounds (
            id SERIAL PRIMARY KEY,
            period TEXT UNIQUE NOT NULL,
            mode INT NOT NULL,
            result_num INT NOT NULL,
            result_color TEXT NOT NULL,
            total_bet NUMERIC(12,2) DEFAULT 0,
            total_payout NUMERIC(12,2) DEFAULT 0,
            platform_profit NUMERIC(12,2) DEFAULT 0,
            created_at TIMESTAMP DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS transactions (
            id SERIAL PRIMARY KEY,
            username TEXT NOT NULL,
            type TEXT NOT NULL,
            amount NUMERIC(12,2) NOT NULL,
            status TEXT DEFAULT 'pending',
            utr TEXT,
            upi_id TEXT,
            notes TEXT,
            created_at TIMESTAMP DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TIMESTAMP DEFAULT NOW()
        );

        INSERT INTO settings (key, value) VALUES
            ('upi_id',        'bigwin@upi'),
            ('min_recharge',  '100'),
            ('min_withdraw',  '200'),
            ('color_mult',    '1.95'),
            ('violet_mult',   '4.5'),
            ('num_mult',      '9'),
            ('game_active',   'true'),
            ('notice',        'Welcome to BigWin! Green/Red=1.95x • Violet=4.5x • Numbers=9x')
        ON CONFLICT (key) DO NOTHING;
    """)
    conn.commit()
    cur.close()
    conn.close()
    print("✅ DB initialized")

# ─────────────────────────────────────────────────────────────
#  AUTH HELPERS
# ─────────────────────────────────────────────────────────────
def token_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'error': 'No token'}), 401
        username = verify_token(token)
        if not username:
            return jsonify({'error': 'Invalid token'}), 401
        return f(username, *args, **kwargs)
    return decorated

def make_token(username):
    secret = os.environ.get('SECRET_KEY', 'bigwin_secret')
    ts = str(int(time.time() // 3600))  # valid 1 hour buckets
    raw = f"{username}:{ts}:{secret}"
    return hashlib.sha256(raw.encode()).hexdigest() + ':' + username

def verify_token(token):
    try:
        sig, username = token.rsplit(':', 1)
        secret = os.environ.get('SECRET_KEY', 'bigwin_secret')
        for offset in [0, -1]:  # allow previous hour too
            ts = str(int(time.time() // 3600) + offset)
            raw = f"{username}:{ts}:{secret}"
            expected = hashlib.sha256(raw.encode()).hexdigest()
            if sig == expected:
                return username
    except:
        pass
    return None

def get_settings():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT key, value FROM settings")
    rows = cur.fetchall()
    cur.close(); conn.close()
    return {r['key']: r['value'] for r in rows}

# ─────────────────────────────────────────────────────────────
#  SMART RESULT ENGINE
# ─────────────────────────────────────────────────────────────
def get_num_data(num):
    if num == 0:   return {'color': 'Violet+Red',   'hex': '#7c3aed'}
    if num == 5:   return {'color': 'Violet+Green', 'hex': '#7c3aed'}
    if num % 2 == 0: return {'color': 'Red',        'hex': '#f0483e'}
    return              {'color': 'Green',           'hex': '#06b96f'}

def smart_result(pending_bets, settings):
    """
    Core platform profit engine:
    - Calculate payout exposure for all 10 numbers
    - Pick number with lowest exposure (platform pays least)
    - Pick from bottom 2 for slight randomness
    """
    import random

    exposure = {i: 0.0 for i in range(10)}
    color_mult   = float(settings.get('color_mult',  1.95))
    violet_mult  = float(settings.get('violet_mult', 4.5))
    num_mult     = float(settings.get('num_mult',    9))

    for bet in pending_bets:
        amt  = float(bet['amount'])
        odds = float(bet['odds'])
        choice = str(bet['choice'])

        for i in range(10):
            nd = get_num_data(i)
            would_win = False
            if choice == 'green'  and 'Green'  in nd['color']: would_win = True
            if choice == 'red'    and 'Red'    in nd['color']: would_win = True
            if choice == 'violet' and 'Violet' in nd['color']: would_win = True
            if choice == str(i):                               would_win = True
            if would_win:
                exposure[i] += amt * odds

    if not pending_bets:
        return random.randint(0, 9)

    # Sort by exposure ascending, pick cheapest 2
    sorted_nums = sorted(exposure.items(), key=lambda x: x[1])
    cheapest_2  = sorted_nums[:2]

    # If all zero (unlikely), pick random
    if all(v == 0 for _, v in cheapest_2):
        return random.randint(0, 9)

    result_num = int(random.choice(cheapest_2)[0])
    return result_num

# ─────────────────────────────────────────────────────────────
#  ROUTES — SERVE FRONTEND
# ─────────────────────────────────────────────────────────────
@app.route('/')
def index():
    return send_from_directory('static', 'index.html')

@app.route('/admin')
def admin():
    return send_from_directory('static', 'admin.html')

@app.route('/static/<path:filename>')
def static_files(filename):
    return send_from_directory('static', filename)

# ─────────────────────────────────────────────────────────────
#  AUTH ROUTES
# ─────────────────────────────────────────────────────────────
@app.route('/api/register', methods=['POST'])
def register():
    data = request.json
    username = data.get('username', '').strip().lower()
    password = data.get('password', '')
    mobile   = data.get('mobile', '')
    ref_by   = data.get('referredBy', '')

    if not username or not password:
        return jsonify({'error': 'Username and password required'}), 400
    if len(password) < 6:
        return jsonify({'error': 'Password min 6 characters'}), 400

    pw_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    ref_code = secrets.token_hex(4).upper()

    conn = get_db()
    cur  = conn.cursor()
    try:
        cur.execute("""
            INSERT INTO users (username, password_hash, mobile, referral_code, referred_by)
            VALUES (%s, %s, %s, %s, %s) RETURNING *
        """, (username, pw_hash, mobile, ref_code, ref_by or None))
        user = dict(cur.fetchone())
        conn.commit()

        # Referral bonus
        if ref_by:
            cur.execute("UPDATE users SET balance = balance + 50 WHERE username = %s", (ref_by,))
            conn.commit()

        token = make_token(username)
        return jsonify({'token': token, 'user': safe_user(user)})
    except psycopg2.errors.UniqueViolation:
        conn.rollback()
        return jsonify({'error': 'Username already taken'}), 409
    finally:
        cur.close(); conn.close()

@app.route('/api/login', methods=['POST'])
def login():
    data     = request.json
    username = data.get('username', '').strip().lower()
    password = data.get('password', '')

    conn = get_db()
    cur  = conn.cursor()
    cur.execute("SELECT * FROM users WHERE username = %s", (username,))
    user = cur.fetchone()
    cur.close(); conn.close()

    if not user:
        return jsonify({'error': 'User not found'}), 404
    if user['status'] == 'blocked':
        return jsonify({'error': 'Account blocked. Contact support.'}), 403
    if not bcrypt.checkpw(password.encode(), user['password_hash'].encode()):
        return jsonify({'error': 'Wrong password'}), 401

    token = make_token(username)
    return jsonify({'token': token, 'user': safe_user(dict(user))})

def safe_user(u):
    return {
        'username':     u['username'],
        'balance':      float(u['balance']),
        'mobile':       u.get('mobile', ''),
        'referralCode': u.get('referral_code', ''),
        'wins':         u.get('wins', 0),
        'losses':       u.get('losses', 0),
        'status':       u.get('status', 'active'),
    }

# ─────────────────────────────────────────────────────────────
#  GAME ROUTES
# ─────────────────────────────────────────────────────────────
@app.route('/api/settings', methods=['GET'])
def get_settings_route():
    return jsonify(get_settings())

@app.route('/api/bet', methods=['POST'])
@token_required
def place_bet(username):
    data   = request.json
    mode   = int(data.get('mode', 1))
    period = data.get('period', '')
    choice = data.get('choice', '')
    amount = float(data.get('amount', 0))
    odds   = float(data.get('odds', 1.95))
    label  = data.get('label', choice)

    if amount < 10:
        return jsonify({'error': 'Minimum bet ₹10'}), 400

    conn = get_db()
    cur  = conn.cursor()

    # Check balance
    cur.execute("SELECT balance, status FROM users WHERE username = %s", (username,))
    user = cur.fetchone()
    if not user or user['status'] == 'blocked':
        cur.close(); conn.close()
        return jsonify({'error': 'Account issue'}), 403
    if float(user['balance']) < amount:
        cur.close(); conn.close()
        return jsonify({'error': 'Insufficient balance'}), 400

    # Deduct balance
    cur.execute("UPDATE users SET balance = balance - %s WHERE username = %s", (amount, username))

    # Insert bet
    cur.execute("""
        INSERT INTO bets (username, mode, period, choice, label, amount, odds)
        VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id
    """, (username, mode, period, choice, label, amount, odds))
    bet_id = cur.fetchone()['id']
    conn.commit()
    cur.close(); conn.close()

    return jsonify({'success': True, 'betId': bet_id})

@app.route('/api/resolve', methods=['POST'])
@token_required
def resolve_round(username):
    """
    Called when timer hits 0.
    Runs smart result engine and settles all pending bets.
    """
    data   = request.json
    mode   = int(data.get('mode', 1))
    period = data.get('period', '')

    conn = get_db()
    cur  = conn.cursor()
    settings = get_settings()

    # Get all pending bets this round (ALL users for real multi-user)
    cur.execute("""
        SELECT * FROM bets
        WHERE mode = %s AND period = %s AND status = 'pending'
    """, (mode, period))
    pending = [dict(r) for r in cur.fetchall()]

    # Run smart result engine
    result_num = smart_result(pending, settings)
    nd = get_num_data(result_num)

    # Settle all bets
    total_bet    = sum(float(b['amount']) for b in pending)
    total_payout = 0.0

    for bet in pending:
        amt  = float(bet['amount'])
        odds = float(bet['odds'])
        won  = False

        if bet['choice'] == 'green'  and 'Green'  in nd['color']: won = True
        if bet['choice'] == 'red'    and 'Red'    in nd['color']: won = True
        if bet['choice'] == 'violet' and 'Violet' in nd['color']: won = True
        if bet['choice'] == str(result_num):                       won = True

        if won:
            win_amt = round(amt * odds, 2)
            total_payout += win_amt
            cur.execute("""
                UPDATE bets SET status='win', win_amt=%s, result_num=%s WHERE id=%s
            """, (win_amt, result_num, bet['id']))
            cur.execute("""
                UPDATE users SET balance=balance+%s, wins=wins+1, total_won=total_won+%s
                WHERE username=%s
            """, (win_amt, win_amt, bet['username']))
        else:
            cur.execute("""
                UPDATE bets SET status='lose', result_num=%s WHERE id=%s
            """, (result_num, bet['id']))
            cur.execute("""
                UPDATE users SET losses=losses+1 WHERE username=%s
            """, (bet['username'],))

    # Update total_bet stats
    if pending:
        cur.execute("""
            UPDATE users SET total_bet=total_bet+%s WHERE username=%s
        """, (total_bet, username))

    # Save round
    profit = round(total_bet - total_payout, 2)
    cur.execute("""
        INSERT INTO rounds (period, mode, result_num, result_color, total_bet, total_payout, platform_profit)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (period) DO NOTHING
    """, (period, mode, result_num, nd['color'], total_bet, total_payout, profit))

    conn.commit()

    # Get updated balance for requesting user
    cur.execute("SELECT balance FROM users WHERE username=%s", (username,))
    new_bal = float(cur.fetchone()['balance'])
    cur.close(); conn.close()

    return jsonify({
        'result': result_num,
        'color':  nd['color'],
        'hex':    nd['hex'],
        'profit': profit,
        'newBalance': new_bal
    })

@app.route('/api/history/<int:mode>', methods=['GET'])
@token_required
def get_history(username, mode):
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("""
        SELECT * FROM rounds WHERE mode=%s ORDER BY created_at DESC LIMIT 100
    """, (mode,))
    rows = [dict(r) for r in cur.fetchall()]
    cur.close(); conn.close()
    return jsonify(rows)

@app.route('/api/mybets', methods=['GET'])
@token_required
def my_bets(username):
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("""
        SELECT * FROM bets WHERE username=%s ORDER BY created_at DESC LIMIT 50
    """, (username,))
    rows = [dict(r) for r in cur.fetchall()]
    cur.close(); conn.close()
    return jsonify(rows)

@app.route('/api/balance', methods=['GET'])
@token_required
def get_balance(username):
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("SELECT balance FROM users WHERE username=%s", (username,))
    row = cur.fetchone()
    cur.close(); conn.close()
    return jsonify({'balance': float(row['balance']) if row else 0})

# ─────────────────────────────────────────────────────────────
#  RECHARGE / WITHDRAW
# ─────────────────────────────────────────────────────────────
@app.route('/api/recharge', methods=['POST'])
@token_required
def request_recharge(username):
    data   = request.json
    amount = float(data.get('amount', 0))
    utr    = data.get('utr', '').strip()
    settings = get_settings()

    if amount < float(settings.get('min_recharge', 100)):
        return jsonify({'error': f"Minimum recharge ₹{settings['min_recharge']}"}), 400
    if not utr:
        return jsonify({'error': 'UTR number required'}), 400

    conn = get_db()
    cur  = conn.cursor()
    cur.execute("""
        INSERT INTO transactions (username, type, amount, utr, status)
        VALUES (%s, 'recharge', %s, %s, 'pending') RETURNING id
    """, (username, amount, utr))
    txn_id = cur.fetchone()['id']
    conn.commit()
    cur.close(); conn.close()

    return jsonify({'success': True, 'txnId': txn_id, 'message': 'Recharge request submitted. Will be credited within 10 mins.'})

@app.route('/api/withdraw', methods=['POST'])
@token_required
def request_withdraw(username):
    data   = request.json
    amount = float(data.get('amount', 0))
    upi_id = data.get('upiId', '').strip()
    settings = get_settings()

    if amount < float(settings.get('min_withdraw', 200)):
        return jsonify({'error': f"Minimum withdrawal ₹{settings['min_withdraw']}"}), 400
    if not upi_id:
        return jsonify({'error': 'UPI ID required'}), 400

    conn = get_db()
    cur  = conn.cursor()

    cur.execute("SELECT balance FROM users WHERE username=%s", (username,))
    bal = float(cur.fetchone()['balance'])
    if bal < amount:
        cur.close(); conn.close()
        return jsonify({'error': 'Insufficient balance'}), 400

    cur.execute("UPDATE users SET balance=balance-%s WHERE username=%s", (amount, username))
    cur.execute("""
        INSERT INTO transactions (username, type, amount, upi_id, status)
        VALUES (%s, 'withdraw', %s, %s, 'pending') RETURNING id
    """, (username, amount, upi_id))
    txn_id = cur.fetchone()['id']
    conn.commit()
    cur.close(); conn.close()

    return jsonify({'success': True, 'txnId': txn_id, 'message': 'Withdrawal request submitted. Processing within 24 hours.'})

# ─────────────────────────────────────────────────────────────
#  ADMIN ROUTES (protected by admin token)
# ─────────────────────────────────────────────────────────────
def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        admin_pass = os.environ.get('ADMIN_PASSWORD', 'admin123')
        if token != hashlib.sha256(admin_pass.encode()).hexdigest():
            return jsonify({'error': 'Admin access denied'}), 403
        return f(*args, **kwargs)
    return decorated

@app.route('/api/admin/login', methods=['POST'])
def admin_login():
    data     = request.json
    password = data.get('password', '')
    admin_pass = os.environ.get('ADMIN_PASSWORD', 'admin123')
    if password == admin_pass:
        token = hashlib.sha256(admin_pass.encode()).hexdigest()
        return jsonify({'token': token})
    return jsonify({'error': 'Wrong password'}), 401

@app.route('/api/admin/stats', methods=['GET'])
@admin_required
def admin_stats():
    conn = get_db()
    cur  = conn.cursor()

    cur.execute("SELECT COUNT(*) as total, SUM(balance) as total_bal FROM users")
    users = dict(cur.fetchone())

    cur.execute("SELECT SUM(platform_profit) as profit, COUNT(*) as rounds FROM rounds")
    rounds = dict(cur.fetchone())

    cur.execute("SELECT COUNT(*) as cnt, SUM(amount) as amt FROM transactions WHERE type='recharge' AND status='pending'")
    pending_r = dict(cur.fetchone())

    cur.execute("SELECT COUNT(*) as cnt, SUM(amount) as amt FROM transactions WHERE type='withdraw' AND status='pending'")
    pending_w = dict(cur.fetchone())

    cur.close(); conn.close()
    return jsonify({
        'totalUsers':     int(users['total'] or 0),
        'totalBalance':   float(users['total_bal'] or 0),
        'platformProfit': float(rounds['profit'] or 0),
        'totalRounds':    int(rounds['rounds'] or 0),
        'pendingRecharges': {'count': int(pending_r['cnt'] or 0), 'amount': float(pending_r['amt'] or 0)},
        'pendingWithdraws': {'count': int(pending_w['cnt'] or 0), 'amount': float(pending_w['amt'] or 0)},
    })

@app.route('/api/admin/users', methods=['GET'])
@admin_required
def admin_users():
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("SELECT username, balance, wins, losses, total_bet, total_won, status, created_at FROM users ORDER BY created_at DESC LIMIT 200")
    rows = [dict(r) for r in cur.fetchall()]
    cur.close(); conn.close()
    return jsonify(rows)

@app.route('/api/admin/transactions', methods=['GET'])
@admin_required
def admin_transactions():
    status = request.args.get('status', 'pending')
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("""
        SELECT * FROM transactions WHERE status=%s ORDER BY created_at DESC LIMIT 200
    """, (status,))
    rows = [dict(r) for r in cur.fetchall()]
    cur.close(); conn.close()
    return jsonify(rows)

@app.route('/api/admin/approve-recharge/<int:txn_id>', methods=['POST'])
@admin_required
def approve_recharge(txn_id):
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("SELECT * FROM transactions WHERE id=%s AND type='recharge' AND status='pending'", (txn_id,))
    txn = cur.fetchone()
    if not txn:
        cur.close(); conn.close()
        return jsonify({'error': 'Transaction not found'}), 404

    cur.execute("UPDATE transactions SET status='approved' WHERE id=%s", (txn_id,))
    cur.execute("UPDATE users SET balance=balance+%s WHERE username=%s", (txn['amount'], txn['username']))
    conn.commit()
    cur.close(); conn.close()
    return jsonify({'success': True})

@app.route('/api/admin/approve-withdraw/<int:txn_id>', methods=['POST'])
@admin_required
def approve_withdraw(txn_id):
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("UPDATE transactions SET status='approved' WHERE id=%s AND type='withdraw'", (txn_id,))
    conn.commit()
    cur.close(); conn.close()
    return jsonify({'success': True})

@app.route('/api/admin/reject-txn/<int:txn_id>', methods=['POST'])
@admin_required
def reject_txn(txn_id):
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("SELECT * FROM transactions WHERE id=%s AND status='pending'", (txn_id,))
    txn = cur.fetchone()
    if not txn:
        cur.close(); conn.close()
        return jsonify({'error': 'Not found'}), 404

    # Refund if withdraw
    if txn['type'] == 'withdraw':
        cur.execute("UPDATE users SET balance=balance+%s WHERE username=%s", (txn['amount'], txn['username']))

    cur.execute("UPDATE transactions SET status='rejected' WHERE id=%s", (txn_id,))
    conn.commit()
    cur.close(); conn.close()
    return jsonify({'success': True})

@app.route('/api/admin/settings', methods=['POST'])
@admin_required
def update_settings():
    data = request.json
    conn = get_db()
    cur  = conn.cursor()
    for key, value in data.items():
        cur.execute("""
            INSERT INTO settings (key, value, updated_at) VALUES (%s, %s, NOW())
            ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=NOW()
        """, (key, str(value)))
    conn.commit()
    cur.close(); conn.close()
    return jsonify({'success': True})

@app.route('/api/admin/add-balance', methods=['POST'])
@admin_required
def add_balance():
    data     = request.json
    username = data.get('username')
    amount   = float(data.get('amount', 0))
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("UPDATE users SET balance=balance+%s WHERE username=%s", (amount, username))
    conn.commit()
    cur.close(); conn.close()
    return jsonify({'success': True})

@app.route('/api/admin/block-user', methods=['POST'])
@admin_required
def block_user():
    username = request.json.get('username')
    conn = get_db()
    cur  = conn.cursor()
    cur.execute("UPDATE users SET status='blocked' WHERE username=%s", (username,))
    conn.commit()
    cur.close(); conn.close()
    return jsonify({'success': True})

# ─────────────────────────────────────────────────────────────
#  STARTUP — runs with both Gunicorn AND python app.py
# ─────────────────────────────────────────────────────────────
try:
    init_db()
except Exception as e:
    print(f"⚠️ DB init warning: {e}")

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
