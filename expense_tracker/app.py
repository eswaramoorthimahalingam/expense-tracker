from flask import Flask, render_template, request, redirect, url_for, session, jsonify, g
import sqlite3
import hashlib
from datetime import datetime, timedelta
import calendar
import os
import shutil
import tempfile

app = Flask(__name__)
app.secret_key = 'cutie_expense_tracker_2024'
APP_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DB_PATH = os.path.join(APP_DIR, 'expense_tracker.db')
IS_VERCEL = bool(os.getenv('VERCEL') or os.getenv('VERCEL_ENV'))
DB_PATH = os.path.join(tempfile.gettempdir(), 'expense_tracker.db') if IS_VERCEL else REPO_DB_PATH

def _ensure_db_present():
    if os.path.exists(DB_PATH):
        return
    if IS_VERCEL and os.path.exists(REPO_DB_PATH):
        try:
            shutil.copyfile(REPO_DB_PATH, DB_PATH)
            return
        except OSError:
            pass
    init_db(db_path=DB_PATH)

def get_db():
    _ensure_db_present()
    if 'db' not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA journal_mode=WAL")
        g.db.execute("PRAGMA synchronous=NORMAL")
        g.db.execute("PRAGMA busy_timeout=30000")
    return g.db

@app.teardown_appcontext
def close_db(error=None):
    db = g.pop('db', None)
    if db is not None:
        db.close()

def init_db(db_path=None):
    db_path = db_path or DB_PATH
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        email TEXT,
        avatar TEXT DEFAULT "cat",
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        amount REAL NOT NULL,
        category TEXT NOT NULL,
        emoji TEXT DEFAULT "money",
        note TEXT,
        date TEXT NOT NULL,
        type TEXT DEFAULT "expense",
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id)
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS budgets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        month TEXT NOT NULL,
        budget_amount REAL DEFAULT 0,
        alert_percent INTEGER DEFAULT 80,
        FOREIGN KEY (user_id) REFERENCES users(id)
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS savings_goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        target_amount REAL NOT NULL,
        current_amount REAL DEFAULT 0,
        emoji TEXT DEFAULT "star",
        deadline TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id)
    )''')
    try:
        pwd = hashlib.sha256('demo123'.encode()).hexdigest()
        c.execute("INSERT INTO users (username, password, email, avatar) VALUES (?,?,?,?)",
                  ('demo', pwd, 'demo@cutie.app', 'cat'))
    except sqlite3.IntegrityError:
        pass
    conn.commit()
    conn.close()

def hash_password(pwd):
    return hashlib.sha256(pwd.encode()).hexdigest()

@app.route('/')
def index():
    return redirect(url_for('dashboard') if 'user_id' in session else url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE username=? AND password=?",
                          (username, hash_password(password))).fetchone()
        if user:
            session['user_id']  = user['id']
            session['username'] = user['username']
            session['avatar']   = user['avatar']
            return redirect(url_for('dashboard'))
        error = 'Wrong username or password! Try demo / demo123'
    return render_template('login.html', error=error)

@app.route('/register', methods=['GET', 'POST'])
def register():
    error = None
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        email    = request.form.get('email', '')
        avatar   = request.form.get('avatar', 'cat')
        if not username or not password:
            error = 'Please fill all fields!'
        else:
            try:
                db = get_db()
                db.execute("INSERT INTO users (username, password, email, avatar) VALUES (?,?,?,?)",
                           (username, hash_password(password), email, avatar))
                db.commit()
                return redirect(url_for('login'))
            except sqlite3.IntegrityError:
                error = 'Username already taken!'
    return render_template('register.html', error=error)

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    user_id    = session['user_id']
    now        = datetime.now()
    this_month = request.args.get('month', now.strftime('%Y-%m'))
    try:
        month_dt = datetime.strptime(this_month, '%Y-%m')
    except ValueError:
        month_dt   = now
        this_month = now.strftime('%Y-%m')
    db = get_db()

    # All transactions for selected month
    all_rows = db.execute(
        "SELECT * FROM expenses WHERE user_id=? AND date LIKE ? ORDER BY date DESC",
        (user_id, f'{this_month}%')).fetchall()

    expenses = [e for e in all_rows if e['type'] == 'expense']
    incomes  = [e for e in all_rows if e['type'] == 'income']
    total_expense = sum(e['amount'] for e in expenses)
    total_income  = sum(e['amount'] for e in incomes)
    net = total_income - total_expense

    budget_row = db.execute(
        "SELECT * FROM budgets WHERE user_id=? AND month=?",
        (user_id, this_month)).fetchone()
    budget       = budget_row['budget_amount'] if budget_row else 0
    alert_pct    = budget_row['alert_percent']  if budget_row else 80

    # Budget alert check
    budget_alert = None
    if budget > 0:
        pct_used = (total_expense / budget) * 100
        if pct_used >= 100:
            budget_alert = {'type': 'danger', 'msg': f'🚨 Over budget! Spent ${total_expense:.2f} of ${budget:.2f}', 'pct': 100}
        elif pct_used >= alert_pct:
            budget_alert = {'type': 'warning', 'msg': f'⚠️ {pct_used:.0f}% of budget used — slow down!', 'pct': round(pct_used)}

    # Category breakdown (expenses only)
    cat_data = {}
    for e in expenses:
        cat_data[e['category']] = cat_data.get(e['category'], 0) + e['amount']

    # Daily data
    days_in_month = calendar.monthrange(month_dt.year, month_dt.month)[1]
    daily_exp = {str(i): 0 for i in range(1, days_in_month + 1)}
    daily_inc = {str(i): 0 for i in range(1, days_in_month + 1)}
    for e in expenses:
        day = str(int(e['date'].split('-')[2]))
        daily_exp[day] = daily_exp.get(day, 0) + e['amount']
    for e in incomes:
        day = str(int(e['date'].split('-')[2]))
        daily_inc[day] = daily_inc.get(day, 0) + e['amount']

    # Calendar data — expenses per day
    cal_data = {}
    for e in all_rows:
        d = e['date']
        if d not in cal_data:
            cal_data[d] = []
        cal_data[d].append({'title': e['title'], 'amount': e['amount'], 'type': e['type'],
                             'category': e['category']})

    # 6-month trend
    monthly = []
    sel_year  = month_dt.year
    sel_month = month_dt.month
    for i in range(5, -1, -1):
        total_m = sel_year * 12 + (sel_month - 1) - i
        y = total_m // 12
        m = total_m % 12 + 1
        m_str = f'{y}-{m:02d}'
        label = datetime(y, m, 1).strftime('%b %Y')
        exp_row = db.execute(
            "SELECT SUM(amount) as s FROM expenses WHERE user_id=? AND date LIKE ? AND type='expense'",
            (user_id, f'{m_str}%')).fetchone()
        inc_row = db.execute(
            "SELECT SUM(amount) as s FROM expenses WHERE user_id=? AND date LIKE ? AND type='income'",
            (user_id, f'{m_str}%')).fetchone()
        monthly.append({'month': label, 'expense': exp_row['s'] or 0, 'income': inc_row['s'] or 0})

    # Savings goals
    goals = db.execute(
        "SELECT * FROM savings_goals WHERE user_id=? ORDER BY created_at DESC",
        (user_id,)).fetchall()

    return render_template('dashboard.html',
        all_rows=all_rows, expenses=expenses, incomes=incomes,
        total_expense=total_expense, total_income=total_income, net=net,
        budget=budget, alert_pct=alert_pct, budget_alert=budget_alert,
        cat_data=cat_data, daily_exp=daily_exp, daily_inc=daily_inc,
        cal_data=cal_data, monthly=monthly, goals=goals,
        this_month=this_month, now=month_dt,
        days_in_month=days_in_month)

@app.route('/add_expense', methods=['POST'])
def add_expense():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    data = request.json
    cat_emojis = {
        'Food & Drinks':'food','Shopping':'shop','Transport':'car',
        'Entertainment':'film','Health':'pill','Education':'book',
        'Bills':'bill','Travel':'plane','Salary':'money','Freelance':'laptop',
        'Investment':'chart','Other':'money'
    }
    emoji = cat_emojis.get(data.get('category','Other'), 'money')
    tx_type = data.get('type', 'expense')
    db = get_db()
    db.execute(
        "INSERT INTO expenses (user_id,title,amount,category,emoji,note,date,type) VALUES (?,?,?,?,?,?,?,?)",
        (session['user_id'], data['title'], float(data['amount']),
         data['category'], emoji, data.get('note',''), data['date'], tx_type))
    db.commit()

    # Check budget alert after adding expense
    alert = None
    if tx_type == 'expense':
        this_month = data['date'][:7]
        budget_row = db.execute(
            "SELECT budget_amount, alert_percent FROM budgets WHERE user_id=? AND month=?",
            (session['user_id'], this_month)).fetchone()
        if budget_row and budget_row['budget_amount'] > 0:
            total = db.execute(
                "SELECT SUM(amount) as s FROM expenses WHERE user_id=? AND date LIKE ? AND type='expense'",
                (session['user_id'], f'{this_month}%')).fetchone()['s'] or 0
            pct = (total / budget_row['budget_amount']) * 100
            if pct >= 100:
                alert = {'type': 'danger', 'msg': f'🚨 Over budget! You have spent ${total:.2f} of ${budget_row["budget_amount"]:.2f}'}
            elif pct >= budget_row['alert_percent']:
                alert = {'type': 'warning', 'msg': f'⚠️ {pct:.0f}% of budget used!'}
    return jsonify({'success': True, 'alert': alert})

@app.route('/delete_expense/<int:exp_id>', methods=['DELETE'])
def delete_expense(exp_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    db = get_db()
    db.execute("DELETE FROM expenses WHERE id=? AND user_id=?", (exp_id, session['user_id']))
    db.commit()
    return jsonify({'success': True})

@app.route('/set_budget', methods=['POST'])
def set_budget():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    data = request.json
    db   = get_db()
    row  = db.execute("SELECT id FROM budgets WHERE user_id=? AND month=?",
                      (session['user_id'], data['month'])).fetchone()
    alert_pct = int(data.get('alert_percent', 80))
    if row:
        db.execute("UPDATE budgets SET budget_amount=?, alert_percent=? WHERE user_id=? AND month=?",
                   (float(data['amount']), alert_pct, session['user_id'], data['month']))
    else:
        db.execute("INSERT INTO budgets (user_id,month,budget_amount,alert_percent) VALUES (?,?,?,?)",
                   (session['user_id'], data['month'], float(data['amount']), alert_pct))
    db.commit()
    return jsonify({'success': True})

# ── Savings Goals ──────────────────────────────────────────────────────────
@app.route('/add_goal', methods=['POST'])
def add_goal():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    data = request.json
    db = get_db()
    db.execute(
        "INSERT INTO savings_goals (user_id,title,target_amount,current_amount,emoji,deadline) VALUES (?,?,?,?,?,?)",
        (session['user_id'], data['title'], float(data['target']),
         float(data.get('current', 0)), data.get('emoji','star'), data.get('deadline','')))
    db.commit()
    return jsonify({'success': True})

@app.route('/update_goal/<int:goal_id>', methods=['POST'])
def update_goal(goal_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    data = request.json
    db = get_db()
    db.execute(
        "UPDATE savings_goals SET current_amount=? WHERE id=? AND user_id=?",
        (float(data['current']), goal_id, session['user_id']))
    db.commit()
    return jsonify({'success': True})

@app.route('/delete_goal/<int:goal_id>', methods=['DELETE'])
def delete_goal(goal_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    db = get_db()
    db.execute("DELETE FROM savings_goals WHERE id=? AND user_id=?", (goal_id, session['user_id']))
    db.commit()
    return jsonify({'success': True})

@app.route('/api/calendar')
def api_calendar():
    if 'user_id' not in session:
        return jsonify({})
    month = request.args.get('month', datetime.now().strftime('%Y-%m'))
    db = get_db()
    rows = db.execute(
        "SELECT date, title, amount, type, category FROM expenses WHERE user_id=? AND date LIKE ? ORDER BY date",
        (session['user_id'], f'{month}%')).fetchall()
    cal = {}
    for r in rows:
        d = r['date']
        if d not in cal:
            cal[d] = []
        cal[d].append(dict(r))
    return jsonify(cal)

if __name__ == '__main__':
    init_db(db_path=DB_PATH)
    app.run(debug=True, port=5000, threaded=True)
