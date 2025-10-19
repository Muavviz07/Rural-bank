
import os
from datetime import datetime, timedelta
from io import BytesIO

from dateutil.relativedelta import relativedelta # Added for accurate month calculations
from flask import Flask, render_template, request, redirect, url_for, flash, send_file
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, login_user, login_required, logout_user, current_user, UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get("SECRET_KEY", "dev-secret")
# Check for a production database URL, otherwise use the local SQLite
DATABASE_URL = os.environ.get('DATABASE_URL')
app.config['SQLALCHEMY_DATABASE_URI'] = DATABASE_URL.replace('postgres://', 'postgresql://') if DATABASE_URL else 'sqlite:///rural_bank.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"

# -------------------- Models --------------------

class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    name = db.Column(db.String(120), default="")
    phone = db.Column(db.String(50), default="")
    address = db.Column(db.String(255), default="")
    balance = db.Column(db.Float, default=0.0)
    is_admin = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    transactions = db.relationship("Transaction", backref="user", lazy=True)
    loans = db.relationship("Loan", backref="user", lazy=True)
    notifications = db.relationship("Notification", backref="user", lazy=True)

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return check_password_hash(self.password_hash, pw)


class Transaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    type = db.Column(db.String(30), nullable=False)  # deposit, withdraw, transfer_in, transfer_out, bill
    amount = db.Column(db.Float, nullable=False)
    details = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Loan(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    term_months = db.Column(db.Integer, default=12)
    status = db.Column(db.String(20), default="pending")  # pending/approved/rejected
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    message = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# -------------------- Helpers --------------------

def add_notification(user_id, message):
    note = Notification(user_id=user_id, message=message)
    db.session.add(note)
    db.session.commit()

def compute_interest(balance, annual_rate=0.04):
    # Simple illustrative monthly interest
    monthly = balance * (annual_rate / 12.0)
    return round(monthly, 2)

def ensure_admin_seed():
    if not User.query.filter_by(username="admin").first():
        admin = User(username="admin", email="admin@example.com", is_admin=True, balance=0)
        admin.set_password("admin123")
        db.session.add(admin)
        db.session.commit()

@app.context_processor
def inject_year():
    return {'current_year': datetime.utcnow().year}

# -------------------- Routes: Public --------------------

@app.route('/')
def home():
    return render_template('index.html')

@app.route('/register', methods=['GET','POST'])
def register():
    if request.method == 'POST':
        username = request.form['username'].strip()
        email = request.form['email'].strip()
        password = request.form['password']
        if User.query.filter((User.username==username)|(User.email==email)).first():
            flash("Username or email already exists.", "danger")
            return redirect(url_for('register'))
        u = User(username=username, email=email, balance=0.0)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        flash("Registration successful. Please login.", "success")
        return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        u = User.query.filter_by(username=username).first()
        if u and u.check_password(password):
            login_user(u)
            flash("Login successful!", "success")
            return redirect(url_for('dashboard'))
        else:
            flash("Invalid username or password.", "danger")
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash("You are logged out.", "info")
    return redirect(url_for('home'))

# -------------------- Routes: User --------------------

@app.route('/dashboard')
@login_required
def dashboard():
    txns = Transaction.query.filter_by(user_id=current_user.id).order_by(Transaction.created_at.desc()).limit(10).all()
    monthly_interest = compute_interest(current_user.balance)
    # Data for Chart.js - simple last 6 months sums
    months = []
    deposits = []
    withdrawals = []
    now = datetime.utcnow()

    for i in range(5, -1, -1): # Loop for the last 6 months (0 to 5 months ago)
        # Calculate the start and end of the month 'i' months ago
        month_ago = now - relativedelta(months=i)
        start_of_month = datetime(month_ago.year, month_ago.month, 1)
        end_of_month = start_of_month + relativedelta(months=1) - timedelta(microseconds=1) # End of the current month

        # Query for deposits in the current month
        dsum = db.session.query(db.func.sum(Transaction.amount)).filter(
            Transaction.user_id == current_user.id,
            Transaction.type.in_(["deposit", "transfer_in"]),
            Transaction.created_at >= start_of_month,
            Transaction.created_at <= end_of_month
        ).scalar() or 0.0

        # Query for withdrawals in the current month
        wsum = db.session.query(db.func.sum(Transaction.amount)).filter(
            Transaction.user_id == current_user.id,
            Transaction.type.in_(["withdraw", "transfer_out", "bill"]),
            Transaction.created_at >= start_of_month,
            Transaction.created_at <= end_of_month
        ).scalar() or 0.0

        months.append(start_of_month.strftime("%b %Y"))
        deposits.append(dsum)
        withdrawals.append(wsum)
    notes = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(5).all()
    return render_template('dashboard.html', txns=txns, monthly_interest=monthly_interest,
                           months=months, deposits=deposits, withdrawals=withdrawals, notes=notes)

@app.route('/deposit', methods=['GET','POST'])
@login_required
def deposit():
    if request.method == 'POST':
        try:
            amount = float(request.form['amount'])
        except ValueError:
            flash("Invalid amount. Please enter a valid number.", "danger")
            return redirect(url_for('deposit'))

        if amount <= 0:
            flash("Amount must be positive.", "danger")
            return redirect(url_for('deposit'))
        current_user.balance += amount
        t = Transaction(user_id=current_user.id, type="deposit", amount=amount, details="Cash deposit")
        db.session.add(t)
        db.session.commit() # Commit after successful transaction
        add_notification(current_user.id, f"Deposit successful: ₹{amount:.2f}")
        flash("Deposit successful.", "success")
        return redirect(url_for('dashboard'))
    return render_template('deposit.html')

@app.route('/withdraw', methods=['GET','POST'])
@login_required
def withdraw():
    if request.method == 'POST':
        try:
            amount = float(request.form['amount'])
        except ValueError:
            flash("Invalid amount. Please enter a valid number.", "danger")
            return redirect(url_for('withdraw'))

        if amount <= 0 or amount > current_user.balance:
            flash("Invalid amount or insufficient balance.", "danger")
            return redirect(url_for('withdraw'))
        current_user.balance -= amount
        t = Transaction(user_id=current_user.id, type="withdraw", amount=amount, details="Cash withdrawal")
        db.session.add(t)
        db.session.commit() # Commit after successful transaction
        add_notification(current_user.id, f"Withdrawal successful: ₹{amount:.2f}")
        flash("Withdrawal successful.", "success")
        return redirect(url_for('dashboard'))
    return render_template('withdraw.html')

@app.route('/transfer', methods=['GET','POST'])
@login_required
def transfer():
    if request.method == 'POST':
        try:
            amount = float(request.form['amount'])
        except ValueError:
            flash("Invalid amount. Please enter a valid number.", "danger")
            return redirect(url_for('transfer'))
        to_username = request.form['to_username'].strip()
        if amount <= 0 or amount > current_user.balance:
            flash("Invalid amount or insufficient balance.", "danger")
            return redirect(url_for('transfer'))
        recipient = User.query.filter_by(username=to_username).first()
        if not recipient:
            flash("Recipient not found.", "danger")
            return redirect(url_for('transfer'))
        # perform transfer
        current_user.balance -= amount
        recipient.balance += amount
        db.session.add(Transaction(user_id=current_user.id, type="transfer_out", amount=amount, details=f"To {recipient.username}"))
        db.session.add(Transaction(user_id=recipient.id, type="transfer_in", amount=amount, details=f"From {current_user.username}"))
        db.session.commit() # Commit after successful transaction
        add_notification(current_user.id, f"Transferred ₹{amount:.2f} to {recipient.username}")
        add_notification(recipient.id, f"Received ₹{amount:.2f} from {current_user.username}")
        flash("Transfer successful.", "success")
        return redirect(url_for('dashboard'))
    return render_template('transfer.html')

@app.route('/transactions')
@login_required
def transactions():
    txns = Transaction.query.filter_by(user_id=current_user.id).order_by(Transaction.created_at.desc()).all()
    return render_template('transactions.html', txns=txns)

@app.route('/mini_statement_pdf')
@login_required
def mini_statement_pdf():
    # Generate last 10 transactions PDF
    txns = Transaction.query.filter_by(user_id=current_user.id).order_by(Transaction.created_at.desc()).limit(10).all()
    buf = BytesIO()
    p = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    y = height - 50
    p.setFont("Helvetica-Bold", 14)
    p.drawString(50, y, f"Mini Statement - {current_user.username}")
    y -= 25
    p.setFont("Helvetica", 11)
    p.drawString(50, y, f"Generated on: {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}")
    y -= 30
    p.setFont("Helvetica-Bold", 12)
    p.drawString(50, y, "Type")
    p.drawString(150, y, "Amount")
    p.drawString(250, y, "Details")
    p.drawString(450, y, "Date")
    y -= 18
    p.setFont("Helvetica", 11)
    for t in txns:
        if y < 80:
            p.showPage(); y = height - 50
        p.drawString(50, y, t.type)
        p.drawString(150, y, f"₹{t.amount:.2f}")
        p.drawString(250, y, (t.details or "")[:28])
        p.drawString(450, y, t.created_at.strftime('%Y-%m-%d'))
        y -= 16
    p.showPage()
    p.save()
    buf.seek(0)
    filename = f"mini_statement_{current_user.username}.pdf"
    return send_file(buf, as_attachment=True, download_name=filename, mimetype='application/pdf')

@app.route('/bills', methods=['GET','POST'])
@login_required
def bills():
    if request.method == 'POST':
        try:
            amount = float(request.form['amount'])
        except ValueError:
            flash("Invalid amount. Please enter a valid number.", "danger")
            return redirect(url_for('bills'))

        bill_type = request.form['bill_type']
        if amount <= 0 or amount > current_user.balance:
            flash("Invalid amount or insufficient balance.", "danger")
            return redirect(url_for('bills'))
        current_user.balance -= amount
        db.session.add(Transaction(user_id=current_user.id, type="bill", amount=amount, details=f"{bill_type} bill"))
        db.session.commit() # Commit after successful transaction
        add_notification(current_user.id, f"Paid {bill_type} bill: ₹{amount:.2f}")
        flash(f"{bill_type} bill paid successfully.", "success")
        return redirect(url_for('dashboard'))
    return render_template('bills.html')

@app.route('/loans', methods=['GET','POST'])
@login_required
def loans():
    if request.method == 'POST':
        try:
            amount = float(request.form['amount'])
            term = int(request.form['term_months'])
        except ValueError:
            flash("Invalid amount or term. Please enter valid numbers.", "danger")
            return redirect(url_for('loans'))

        if amount <= 0 or term <= 0:
            flash("Amount and term must be positive.", "danger")
            return redirect(url_for('loans'))
        loan = Loan(user_id=current_user.id, amount=amount, term_months=term, status="pending")
        db.session.add(loan)
        db.session.commit() # Commit after successful loan request
        add_notification(current_user.id, f"Loan request submitted: ₹{amount:.2f} for {term} months")
        flash("Loan request submitted.", "success")
        return redirect(url_for('loans'))
    my_loans = Loan.query.filter_by(user_id=current_user.id).order_by(Loan.created_at.desc()).all()
    return render_template('loans.html', loans=my_loans)

@app.route('/profile', methods=['GET','POST'])
@login_required
def profile():
    if request.method == 'POST':
        current_user.name = request.form['name']
        current_user.phone = request.form['phone']
        current_user.address = request.form['address']
        db.session.commit()
        flash("Profile updated.", "success")
        return redirect(url_for('profile'))
    return render_template('profile.html')

# -------------------- Routes: Admin --------------------

@app.route('/admin')
@login_required
def admin():
    if not current_user.is_admin:
        flash("Admin only.", "warning")
        return redirect(url_for('dashboard'))
    members = User.query.filter_by(is_admin=False).all()
    total_members = len(members)
    total_txns = db.session.query(Transaction).count()
    # Efficiently count members with >=1 transaction
    members_with_txn = db.session.query(Transaction.user_id).distinct().count()
    # Efficiently count members with >=1 deposit
    members_with_deposit = db.session.query(Transaction.user_id).filter_by(type="deposit").distinct().count()
    pending_loans = Loan.query.filter_by(status="pending").all()
    return render_template('admin.html', members=members, total_members=total_members, total_txns=total_txns,
                           members_with_txn=members_with_txn, members_with_deposit=members_with_deposit,
                           pending_loans=pending_loans)

@app.route('/admin/loan/<int:loan_id>/<action>')
@login_required
def admin_loan_action(loan_id, action):
    if not current_user.is_admin:
        flash("Admin only.", "warning")
        return redirect(url_for('dashboard'))
    loan = Loan.query.get_or_404(loan_id)
    if loan.status != "pending":
        flash("Loan already processed.", "info")
        return redirect(url_for('admin'))
    try:
        if action == "approve":
            loan.status = "approved"
            # Credit loan amount to user's balance
            loan.user.balance += loan.amount
            db.session.add(Transaction(user_id=loan.user_id, type="deposit", amount=loan.amount, details="Loan credit"))
            add_notification(loan.user_id, f"Loan approved: ₹{loan.amount:.2f}")
            flash("Loan approved and credited.", "success")
        elif action == "reject":
            loan.status = "rejected"
            add_notification(loan.user_id, "Loan request rejected")
            flash("Loan rejected.", "danger")
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        flash(f"An error occurred: {e}", "danger")
    return redirect(url_for('admin'))

# -------------------- Init CLI --------------------
@app.cli.command("initdb")
def initdb():
    db.drop_all()
    db.create_all()
    ensure_admin_seed()
    print("Database initialized with admin user (admin/admin123).")

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        ensure_admin_seed()
    app.run(debug=True)