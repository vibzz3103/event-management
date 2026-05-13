from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify, Response, send_file
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, date, timedelta
from models import db, User, Event, Participant, Message as ChatMessage, Feedback, Bookmark, Notification, Waitlist, WaitlistPromotion, EventReport, TicketType
from flask_mail import Mail, Message
from functools import wraps
import csv
import io
import uuid
import random
import os
import json
import resend
from google import genai
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Setup APIs
# Hardcoded to bypass any environment loading issues as requested
RESEND_API_KEY = "re_HwVv1XoX_BdR6mipSurS77dDSYvKTNWkx"
GEMINI_API_KEY = "AIzaSyCpzoFocnfSf4g1X0tm_K61Syplyu5n2pI"

resend.api_key = RESEND_API_KEY
if GEMINI_API_KEY:
    _gemini_client = genai.Client(api_key=GEMINI_API_KEY)
else:
    _gemini_client = None

app = Flask(__name__)
app.config['SECRET_KEY'] = 'smart_event_management_secure_key_123'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///event_management.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Email Configuration (Mocked)
app.config['MAIL_SERVER'] = 'smtp.gmail.com'
app.config['MAIL_PORT'] = 587
app.config['MAIL_USE_TLS'] = True
app.config['MAIL_USERNAME'] = 'your_email@gmail.com'
app.config['MAIL_PASSWORD'] = 'your_app_password'
app.config['MAIL_DEFAULT_SENDER'] = 'your_email@gmail.com'
app.config['MAIL_SUPPRESS_SEND'] = True

db.init_app(app)
mail = Mail(app)

CATEGORIES = ['Technology', 'Workshop', 'Music', 'Sports', 'Business', 'Art', 'Science', 'Networking', 'Hackathon', 'General']
AVATAR_COLORS = ['#ff0f39', '#6c5ce7', '#00b894', '#fdcb6e', '#e17055', '#0984e3', '#d63031', '#00cec9', '#e84393', '#2d3436']

# --- Create DB + seed data ---
with app.app_context():
    db.create_all()
    if not User.query.filter_by(username='admin').first():
        hashed_password = generate_password_hash('password123')
        default_admin = User(username='admin', password_hash=hashed_password, role='admin', avatar_color='#ff0f39')
        db.session.add(default_admin)
        db.session.commit()

    # Seed sample events if none exist
    if Event.query.count() == 0:
        sample_events = [
            Event(title='Tech Innovation Summit 2026', description='Join industry leaders for a day of cutting-edge technology talks, AI demos, and networking. Featuring keynotes from top tech CEOs and hands-on workshops on emerging technologies.', date=date(2026, 5, 15), time=datetime.strptime('09:00', '%H:%M').time(), location='Grand Convention Center, Hall A', capacity=200, category='Technology', is_featured=True, host_id=1),
            Event(title='Startup Pitch Night', description='Watch 10 promising startups pitch their ideas to a panel of venture capitalists. Network with founders, investors, and fellow entrepreneurs. Food and drinks provided.', date=date(2026, 5, 20), time=datetime.strptime('18:00', '%H:%M').time(), location='Innovation Hub, Downtown', capacity=100, category='Business', is_featured=True, host_id=1),
            Event(title='Web Development Bootcamp', description='Intensive 1-day bootcamp covering React, Node.js, and modern web development practices. Bring your laptop and get ready to code! All skill levels welcome.', date=date(2026, 6, 1), time=datetime.strptime('10:00', '%H:%M').time(), location='Tech Campus, Room 301', capacity=50, category='Workshop', host_id=1),
            Event(title='Music Festival: Summer Beats', description='An outdoor music festival featuring local and international artists. Multiple stages, food trucks, and art installations. A celebration of music and community.', date=date(2026, 6, 10), time=datetime.strptime('16:00', '%H:%M').time(), location='Central Park Amphitheater', capacity=500, category='Music', is_featured=True, host_id=1),
            Event(title='Hackathon: Code for Good', description='48-hour hackathon focused on building solutions for social impact. Form teams, build prototypes, and compete for prizes. Mentors from top tech companies available.', date=date(2026, 6, 15), time=datetime.strptime('09:00', '%H:%M').time(), location='University Tech Center', capacity=150, category='Hackathon', host_id=1),
            Event(title='Sports Day Championship', description='Annual inter-department sports tournament. Events include basketball, volleyball, soccer, and track & field. Come cheer for your team!', date=date(2026, 5, 25), time=datetime.strptime('08:00', '%H:%M').time(), location='University Sports Complex', capacity=300, category='Sports', host_id=1),
        ]
        db.session.add_all(sample_events)
        db.session.commit()


# --- Decorators ---
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to access this page.', 'danger')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def role_required(*roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if session.get('role') not in roles:
                flash('You do not have permission to access this page.', 'danger')
                return redirect(url_for('index'))
            return f(*args, **kwargs)
        return decorated_function
    return decorator


# --- Helpers ---
def create_notification(user_id, title, message, link=None):
    notif = Notification(user_id=user_id, title=title, message=message, link=link)
    db.session.add(notif)
    db.session.commit()


def promote_next_waitlisted(event_id):
    """Find the next person on the waitlist for this event and offer them the spot."""
    event = Event.query.get(event_id)
    if not event:
        return

    # Check if there's actually a spot open
    current_participants = Participant.query.filter_by(event_id=event_id).count()
    if event.capacity > 0 and current_participants >= event.capacity:
        return  # Still full

    # Check if there's already an active (pending) promotion for this event
    active_promo = WaitlistPromotion.query.filter_by(
        event_id=event_id, status='pending'
    ).filter(WaitlistPromotion.expires_at > datetime.utcnow()).first()
    if active_promo:
        return  # Someone already has an active offer

    # Get next person on the waitlist (lowest position first)
    next_entry = Waitlist.query.filter_by(event_id=event_id).order_by(Waitlist.position.asc()).first()
    if not next_entry:
        return  # No one on waitlist

    # Create a time-limited promotion
    token = str(uuid.uuid4())
    expires = datetime.utcnow() + timedelta(minutes=30)
    promo = WaitlistPromotion(
        waitlist_id=next_entry.id,
        user_id=next_entry.user_id,
        event_id=event_id,
        token=token,
        expires_at=expires,
        status='pending'
    )
    db.session.add(promo)
    db.session.commit()

    user = User.query.get(next_entry.user_id)
    confirm_url = url_for('waitlist_confirm', token=token, _external=True)

    # In-app notification
    create_notification(
        next_entry.user_id,
        'A spot opened up! 🎉',
        f'A spot just opened in {event.title}! You have 30 minutes to confirm.',
        confirm_url
    )

    # Email notification via Resend
    if user and user.email:
        try:
            html_body = f"""
            <div style="font-family: sans-serif; max-width: 600px; margin: auto;">
                <h2 style="color: #ff0f39;">🎉 A Spot Opened Up!</h2>
                <p>Hello <b>{user.username}</b>,</p>
                <p>Great news! A spot has opened in <strong>{event.title}</strong> and you're next on the waitlist!</p>
                <ul>
                    <li><b>Date:</b> {event.date.strftime('%B %d, %Y')}</li>
                    <li><b>Time:</b> {event.time.strftime('%I:%M %p')}</li>
                    <li><b>Location:</b> {event.location}</li>
                </ul>
                <p style="color: #d63031; font-weight: bold;">⏰ You have 30 minutes to confirm your spot before it goes to the next person.</p>
                <div style="text-align: center; margin-top: 20px;">
                    <a href="{confirm_url}" style="display: inline-block; background: #ff0f39; color: white; padding: 14px 32px; border-radius: 8px; text-decoration: none; font-weight: bold; font-size: 16px;">Confirm My Spot</a>
                </div>
                <p style="margin-top: 20px; font-size: 12px; color: #71717a;">This link expires at {expires.strftime('%I:%M %p UTC')}. If you don't confirm in time, the spot will be offered to the next person.</p>
            </div>
            """
            params = {
                "from": "SmartEvent <onboarding@resend.dev>",
                "to": [user.email],
                "subject": f"🎉 A spot opened in {event.title}!",
                "html": html_body
            }
            resend.Emails.send(params)
            print(f"Waitlist promotion email sent to {user.email}")
        except Exception as e:
            print(f"Waitlist email error: {e}")


def generate_event_report(event_id):
    """Generate a post-event report using stats + Gemini AI. Only runs once per event."""
    existing = EventReport.query.filter_by(event_id=event_id).first()
    if existing:
        return existing

    event = Event.query.get(event_id)
    if not event or event.date >= date.today():
        return None

    # Calculate stats
    total_regs = Participant.query.filter_by(event_id=event_id).count()
    total_checkins = Participant.query.filter_by(event_id=event_id, checked_in=True).count()
    attendance_rate = round((total_checkins / total_regs * 100), 1) if total_regs > 0 else 0

    feedbacks = Feedback.query.filter_by(event_id=event_id).all()
    total_reviews = len(feedbacks)
    avg_rating = round(sum(f.rating for f in feedbacks) / total_reviews, 1) if total_reviews > 0 else 0
    feedback_texts = [f.comment for f in feedbacks if f.comment and f.comment.strip()]

    # Default values if Gemini is unavailable
    sentiment = 'neutral'
    ai_summary = f'{event.title} had {total_regs} registrations with a {attendance_rate}% attendance rate.'
    if total_reviews > 0:
        ai_summary += f' The event received {total_reviews} reviews with an average rating of {avg_rating}/5.'

    # Use Gemini for sentiment analysis and summary
    if _gemini_client and (feedback_texts or total_regs > 0):
        feedback_block = '\n'.join([f'- "{t}"' for t in feedback_texts[:20]]) if feedback_texts else 'No written feedback submitted.'

        prompt = f"""You are an event analytics AI. Analyze this post-event data and generate a report.

Event: {event.title}
Category: {event.category}
Date: {event.date.strftime('%B %d, %Y')}
Location: {event.location}
Capacity: {event.capacity}
Total Registrations: {total_regs}
Total Check-ins: {total_checkins}
Attendance Rate: {attendance_rate}%
Average Rating: {avg_rating}/5 ({total_reviews} reviews)

Feedback comments:
{feedback_block}

Respond in pure JSON with these keys:
1. "sentiment": one of "positive", "mixed", "negative", or "neutral" based on the feedback
2. "summary": A professional 3-4 sentence summary paragraph analyzing event performance, attendance, and audience reception. Use HTML like <br> for formatting if needed. Be specific with numbers.
Do NOT wrap in markdown code blocks. Return raw JSON only."""

        try:
            response = _gemini_client.models.generate_content(
                model='gemini-2.5-flash-lite',
                contents=prompt
            )
            resp_text = response.text.strip()
            if resp_text.startswith('```json'):
                resp_text = resp_text[7:]
                if resp_text.endswith('```'):
                    resp_text = resp_text[:-3]
            elif resp_text.startswith('```'):
                resp_text = resp_text[3:]
                if resp_text.endswith('```'):
                    resp_text = resp_text[:-3]

            data = json.loads(resp_text)
            sentiment = data.get('sentiment', 'neutral')
            ai_summary = data.get('summary', ai_summary)
        except Exception as e:
            print(f'Report generation AI error: {e}')

    # Build report HTML for email
    sentiment_color = {'positive': '#00b894', 'mixed': '#fdcb6e', 'negative': '#d63031', 'neutral': '#6c5ce7'}.get(sentiment, '#6c5ce7')
    report_html = f"""
    <div style="font-family: sans-serif; max-width: 600px; margin: auto;">
        <h2 style="color: #ff0f39;">📊 Post-Event Report: {event.title}</h2>
        <p style="color: #71717a;">{event.date.strftime('%B %d, %Y')} · {event.location}</p>
        <table style="width: 100%; border-collapse: collapse; margin: 20px 0;">
            <tr>
                <td style="padding: 12px; background: #f4f4f5; border-radius: 8px 0 0 0; text-align: center; width: 25%;">
                    <div style="font-size: 24px; font-weight: bold;">{total_regs}</div>
                    <div style="font-size: 12px; color: #71717a;">Registrations</div>
                </td>
                <td style="padding: 12px; background: #f4f4f5; text-align: center; width: 25%;">
                    <div style="font-size: 24px; font-weight: bold;">{total_checkins}</div>
                    <div style="font-size: 12px; color: #71717a;">Check-ins</div>
                </td>
                <td style="padding: 12px; background: #f4f4f5; text-align: center; width: 25%;">
                    <div style="font-size: 24px; font-weight: bold;">{attendance_rate}%</div>
                    <div style="font-size: 12px; color: #71717a;">Attendance</div>
                </td>
                <td style="padding: 12px; background: #f4f4f5; border-radius: 0 8px 0 0; text-align: center; width: 25%;">
                    <div style="font-size: 24px; font-weight: bold;">{'⭐' * round(avg_rating)} {avg_rating}</div>
                    <div style="font-size: 12px; color: #71717a;">{total_reviews} reviews</div>
                </td>
            </tr>
        </table>
        <div style="padding: 16px; background: #f9fafb; border-radius: 8px; border-left: 4px solid {sentiment_color}; margin: 16px 0;">
            <div style="font-size: 12px; color: #71717a; text-transform: uppercase; letter-spacing: 1px; margin-bottom: 8px;">Sentiment: <span style="color: {sentiment_color}; font-weight: bold;">{sentiment.upper()}</span></div>
            <p style="margin: 0; color: #374151;">{ai_summary}</p>
        </div>
    </div>
    """

    # Save report
    report = EventReport(
        event_id=event_id,
        total_registrations=total_regs,
        total_checkins=total_checkins,
        attendance_rate=attendance_rate,
        average_rating=avg_rating,
        total_reviews=total_reviews,
        sentiment=sentiment,
        ai_summary=ai_summary,
        report_html=report_html
    )
    db.session.add(report)
    db.session.commit()

    # Email report to organizer
    if event.host_id:
        host = User.query.get(event.host_id)
        if host and host.email:
            try:
                resend.Emails.send({
                    'from': 'SmartEvent <onboarding@resend.dev>',
                    'to': [host.email],
                    'subject': f'📊 Post-Event Report: {event.title}',
                    'html': report_html
                })
                print(f'Report email sent to {host.email}')
            except Exception as e:
                print(f'Report email error: {e}')

        create_notification(
            event.host_id,
            'Post-Event Report Ready 📊',
            f'Your report for {event.title} is ready to view.',
            url_for('event_participants', id=event_id)
        )

    return report


# --- Context Processor (inject data into all templates) ---
@app.context_processor
def inject_globals():
    unread_count = 0
    if 'user_id' in session:
        unread_count = Notification.query.filter_by(user_id=session['user_id'], is_read=False).count()
    return dict(categories=CATEGORIES, unread_notif_count=unread_count)


# ============================================================
#                     PUBLIC ROUTES
# ============================================================

@app.route('/')
def index():
    category_filter = request.args.get('category', '')
    search_query = request.args.get('q', '')
    time_filter = request.args.get('time', '')

    query = Event.query

    if category_filter:
        query = query.filter_by(category=category_filter)
    if search_query:
        query = query.filter(Event.title.ilike(f'%{search_query}%') | Event.description.ilike(f'%{search_query}%'))
    if time_filter == 'upcoming':
        query = query.filter(Event.date >= date.today())
    elif time_filter == 'past':
        query = query.filter(Event.date < date.today())
    elif time_filter == 'this_week':
        week_end = date.today() + timedelta(days=7)
        query = query.filter(Event.date >= date.today(), Event.date <= week_end)

    events = query.order_by(Event.date).all()
    featured_events = Event.query.filter_by(is_featured=True).filter(Event.date >= date.today()).limit(3).all()

    # Check bookmarks for logged in user
    bookmarked_ids = []
    if 'user_id' in session:
        bookmarked_ids = [b.event_id for b in Bookmark.query.filter_by(user_id=session['user_id']).all()]

    return render_template('index.html', events=events, featured_events=featured_events,
                           current_category=category_filter, search_query=search_query,
                           time_filter=time_filter, bookmarked_ids=bookmarked_ids,
                           today=date.today(), categories=CATEGORIES)


@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        username = request.form['username']
        email = request.form['email']
        password = request.form['password']
        role = request.form['role']

        if User.query.filter_by(username=username).first():
            flash('Username already exists.', 'danger')
            return redirect(url_for('signup'))
        if User.query.filter_by(email=email).first():
            flash('Email already registered.', 'danger')
            return redirect(url_for('signup'))

        hashed_password = generate_password_hash(password)
        color = random.choice(AVATAR_COLORS)
        new_user = User(username=username, email=email, password_hash=hashed_password, role=role, avatar_color=color)
        db.session.add(new_user)
        db.session.commit()

        create_notification(new_user.id, 'Welcome! 🎉', f'Welcome to SmartEvent, {username}! Start exploring events now.', url_for('index'))
        flash('Registration successful! Please log in.', 'success')
        return redirect(url_for('login'))

    return render_template('signup.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password_hash, password) and user.role != 'admin':
            session['user_id'] = user.id
            session['role'] = user.role
            session['username'] = user.username
            session['avatar_color'] = user.avatar_color
            flash(f'Welcome back, {user.username}!', 'success')

            if user.role == 'organizer':
                return redirect(url_for('organizer_dashboard'))
            return redirect(url_for('index'))
        else:
            flash('Invalid username or password.', 'danger')

    return render_template('login.html')


@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password_hash, password) and user.role == 'admin':
            session['user_id'] = user.id
            session['role'] = user.role
            session['username'] = user.username
            session['avatar_color'] = user.avatar_color or '#ff0f39'
            flash('Admin login successful!', 'success')
            return redirect(url_for('admin_dashboard'))
        else:
            flash('Invalid admin credentials.', 'danger')

    return render_template('admin_login.html')


@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('index'))


# ============================================================
#                     EVENT DETAIL & REGISTRATION
# ============================================================

@app.route('/event/<int:id>')
def event_detail(id):
    event = Event.query.get_or_404(id)
    feedbacks = Feedback.query.filter_by(event_id=id).order_by(Feedback.created_at.desc()).limit(10).all()
    is_bookmarked = False
    is_registered = False
    is_on_waitlist = False
    waitlist_position = 0
    user_feedback = None

    if 'user_id' in session:
        is_bookmarked = Bookmark.query.filter_by(user_id=session['user_id'], event_id=id).first() is not None
        is_registered = Participant.query.filter_by(event_id=id, user_id=session['user_id']).first() is not None
        user_feedback = Feedback.query.filter_by(event_id=id, user_id=session['user_id']).first()
        wl_entry = Waitlist.query.filter_by(user_id=session['user_id'], event_id=id).first()
        if wl_entry:
            is_on_waitlist = True
            waitlist_position = wl_entry.position

    waitlist_count = Waitlist.query.filter_by(event_id=id).count()
    ticket_types = TicketType.query.filter_by(event_id=id).all()

    return render_template('event_detail.html', event=event, feedbacks=feedbacks,
                           is_bookmarked=is_bookmarked, is_registered=is_registered,
                           is_on_waitlist=is_on_waitlist, waitlist_position=waitlist_position,
                           waitlist_count=waitlist_count, ticket_types=ticket_types,
                           user_feedback=user_feedback, today=date.today())


@app.route('/register/<int:event_id>', methods=['GET', 'POST'])
def register(event_id):
    event = Event.query.get_or_404(event_id)
    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email']
        phone = request.form['phone']

        if Participant.query.filter_by(event_id=event.id, email=email).first():
            flash('You are already registered for this event.', 'warning')
            return redirect(url_for('register', event_id=event.id))

        # Get selected ticket type
        ticket_type_id = request.form.get('ticket_type_id')
        selected_ticket_type = None
        if ticket_type_id:
            selected_ticket_type = TicketType.query.get(int(ticket_type_id))
            if selected_ticket_type and selected_ticket_type.event_id != event.id:
                selected_ticket_type = None

        # Check per-tier capacity if a ticket type is selected
        if selected_ticket_type:
            if selected_ticket_type.is_sold_out:
                flash(f'{selected_ticket_type.name} tickets are sold out.', 'danger')
                return redirect(url_for('register', event_id=event.id))
            if not selected_ticket_type.is_on_sale:
                flash(f'{selected_ticket_type.name} tickets are no longer on sale.', 'danger')
                return redirect(url_for('register', event_id=event.id))

        # Check overall event capacity
        current_participants = Participant.query.filter_by(event_id=event.id).count()
        if event.capacity > 0 and current_participants >= event.capacity:
            # Event full — add to waitlist if logged in
            user_id_for_wl = session.get('user_id')
            if user_id_for_wl:
                existing_wl = Waitlist.query.filter_by(user_id=user_id_for_wl, event_id=event.id).first()
                if not existing_wl:
                    max_pos = db.session.query(db.func.max(Waitlist.position)).filter_by(event_id=event.id).scalar() or 0
                    wl = Waitlist(user_id=user_id_for_wl, event_id=event.id, position=max_pos + 1)
                    db.session.add(wl)
                    db.session.commit()
                    create_notification(user_id_for_wl, 'Waitlisted 📋',
                                        f'You are #{max_pos + 1} on the waitlist for {event.title}.',
                                        url_for('event_detail', id=event.id))
                    flash(f'Event is full — you\'ve been added to the waitlist at position #{max_pos + 1}.', 'info')
                else:
                    flash(f'You are already on the waitlist at position #{existing_wl.position}.', 'info')
            else:
                flash('Sorry, this event is full. Log in to join the waitlist.', 'danger')
            return redirect(url_for('event_detail', id=event.id))

        user_id = session.get('user_id') if session.get('role') == 'participant' else None
        checkin_code = str(uuid.uuid4())
        new_participant = Participant(name=name, email=email, phone=phone, event_id=event.id,
                                     user_id=user_id, checkin_code=checkin_code,
                                     ticket_type_id=selected_ticket_type.id if selected_ticket_type else None)
        db.session.add(new_participant)
        db.session.commit()

        # Create notification
        if user_id:
            create_notification(user_id, 'Registration Confirmed! 🎟️',
                                f'You are registered for {event.title}. Your ticket is ready!',
                                url_for('ticket', participant_id=new_participant.id))

        # Notify event host
        if event.host_id:
            create_notification(event.host_id, 'New Registration! 👤',
                                f'{name} just registered for {event.title}.',
                                url_for('event_participants', id=event.id))

        # Send Email via Resend
        try:
            html_body = f"""
            <div style="font-family: sans-serif; max-width: 600px; margin: auto;">
                <h2 style="color: #ff0f39;">SmartEvent Confirmation</h2>
                <p>Hello <b>{name}</b>,</p>
                <p>You have successfully registered for <strong>{event.title}</strong>.</p>
                <ul>
                    <li><b>Date:</b> {event.date.strftime('%B %d, %Y')}</li>
                    <li><b>Time:</b> {event.time.strftime('%I:%M %p')}</li>
                    <li><b>Location:</b> {event.location}</li>
                </ul>
                <div style="background: #f4f4f5; padding: 20px; border-radius: 8px; text-align: center; margin-top: 20px;">
                    <p style="margin: 0; color: #71717a;">Your Check-in ID</p>
                    <h3 style="margin: 5px 0 0 0; letter-spacing: 2px;">{checkin_code[:12]}</h3>
                </div>
            </div>
            """
            params = {
                "from": "SmartEvent <onboarding@resend.dev>",
                "to": [email],
                "subject": f"Your Ticket: {event.title}",
                "html": html_body
            }
            response = resend.Emails.send(params)
            print("Resend Success Response:", response)
        except Exception as e:
            print("==== RESEND EMAIL ERROR ====")
            print(e)
            print("Make sure you are registering with the EXACT email address you used to create your Resend account, since you are using the onboarding@resend.dev testing domain.")
            print("============================")

        flash('Registration successful! View your ticket below.', 'success')
        return redirect(url_for('ticket', participant_id=new_participant.id))

    ticket_types = TicketType.query.filter_by(event_id=event_id).all()
    return render_template('register.html', event=event, ticket_types=ticket_types)



# ============================================================
#                     WAITLIST SYSTEM
# ============================================================

@app.route('/event/<int:id>/join-waitlist', methods=['POST'])
@login_required
def join_waitlist(id):
    event = Event.query.get_or_404(id)
    user_id = session['user_id']

    # Check if already registered
    if Participant.query.filter_by(event_id=id, user_id=user_id).first():
        flash('You are already registered for this event.', 'warning')
        return redirect(url_for('event_detail', id=id))

    # Check if already on waitlist
    existing = Waitlist.query.filter_by(user_id=user_id, event_id=id).first()
    if existing:
        flash(f'You are already on the waitlist at position #{existing.position}.', 'info')
        return redirect(url_for('event_detail', id=id))

    max_pos = db.session.query(db.func.max(Waitlist.position)).filter_by(event_id=id).scalar() or 0
    wl = Waitlist(user_id=user_id, event_id=id, position=max_pos + 1)
    db.session.add(wl)
    db.session.commit()

    create_notification(user_id, 'Waitlisted 📋',
                        f'You are #{max_pos + 1} on the waitlist for {event.title}.',
                        url_for('event_detail', id=id))
    flash(f'You\'ve been added to the waitlist at position #{max_pos + 1}!', 'success')
    return redirect(url_for('event_detail', id=id))


@app.route('/event/<int:id>/cancel', methods=['POST'])
@login_required
def cancel_registration(id):
    event = Event.query.get_or_404(id)
    user_id = session['user_id']

    participant = Participant.query.filter_by(event_id=id, user_id=user_id).first()
    if not participant:
        flash('You are not registered for this event.', 'warning')
        return redirect(url_for('event_detail', id=id))

    if participant.checked_in:
        flash('Cannot cancel — you have already checked in.', 'danger')
        return redirect(url_for('event_detail', id=id))

    db.session.delete(participant)
    db.session.commit()

    flash('Your registration has been cancelled.', 'info')

    # Notify event host
    if event.host_id:
        user = User.query.get(user_id)
        create_notification(event.host_id, 'Registration Cancelled ❌',
                            f'{user.username} cancelled their registration for {event.title}.',
                            url_for('event_participants', id=event.id))

    # Promote next person on waitlist
    promote_next_waitlisted(id)

    return redirect(url_for('event_detail', id=id))


@app.route('/event/<int:id>/leave-waitlist', methods=['POST'])
@login_required
def leave_waitlist(id):
    user_id = session['user_id']
    entry = Waitlist.query.filter_by(user_id=user_id, event_id=id).first()
    if entry:
        removed_pos = entry.position
        db.session.delete(entry)
        # Reorder remaining positions
        remaining = Waitlist.query.filter_by(event_id=id).filter(Waitlist.position > removed_pos).order_by(Waitlist.position.asc()).all()
        for item in remaining:
            item.position -= 1
        db.session.commit()
        flash('You have left the waitlist.', 'info')
    else:
        flash('You are not on the waitlist for this event.', 'warning')
    return redirect(url_for('event_detail', id=id))


@app.route('/waitlist/confirm/<token>')
@login_required
def waitlist_confirm(token):
    promo = WaitlistPromotion.query.filter_by(token=token).first_or_404()
    event = Event.query.get_or_404(promo.event_id)
    user = User.query.get_or_404(promo.user_id)

    # Check ownership
    if promo.user_id != session['user_id']:
        flash('This confirmation link is not for your account.', 'danger')
        return redirect(url_for('index'))

    # Check if already confirmed or expired
    if promo.status == 'confirmed':
        flash('You have already confirmed your spot!', 'info')
        return redirect(url_for('event_detail', id=event.id))

    if promo.status in ('expired', 'skipped'):
        flash('This confirmation link has expired. The spot has been offered to the next person.', 'danger')
        return redirect(url_for('event_detail', id=event.id))

    if datetime.utcnow() > promo.expires_at:
        promo.status = 'expired'
        db.session.commit()
        # Remove from waitlist and promote next
        wl_entry = Waitlist.query.get(promo.waitlist_id)
        if wl_entry:
            db.session.delete(wl_entry)
            db.session.commit()
        promote_next_waitlisted(event.id)
        flash('Sorry, your 30-minute window has expired. The spot has been offered to the next person.', 'danger')
        return redirect(url_for('event_detail', id=event.id))

    return render_template('waitlist_confirm.html', promo=promo, event=event, user=user)


@app.route('/waitlist/confirm/<token>/accept', methods=['POST'])
@login_required
def waitlist_accept(token):
    promo = WaitlistPromotion.query.filter_by(token=token).first_or_404()
    event = Event.query.get_or_404(promo.event_id)
    user = User.query.get_or_404(promo.user_id)

    if promo.user_id != session['user_id']:
        flash('This confirmation link is not for your account.', 'danger')
        return redirect(url_for('index'))

    if promo.status != 'pending' or datetime.utcnow() > promo.expires_at:
        promo.status = 'expired'
        db.session.commit()
        wl_entry = Waitlist.query.get(promo.waitlist_id)
        if wl_entry:
            db.session.delete(wl_entry)
            db.session.commit()
        promote_next_waitlisted(event.id)
        flash('Sorry, your 30-minute window has expired.', 'danger')
        return redirect(url_for('event_detail', id=event.id))

    # Confirm the spot — create a Participant record
    checkin_code = str(uuid.uuid4())
    new_participant = Participant(
        name=user.username,
        email=user.email or '',
        phone='',
        event_id=event.id,
        user_id=user.id,
        checkin_code=checkin_code
    )
    db.session.add(new_participant)

    promo.status = 'confirmed'

    # Remove from waitlist
    wl_entry = Waitlist.query.get(promo.waitlist_id)
    if wl_entry:
        removed_pos = wl_entry.position
        db.session.delete(wl_entry)
        # Reorder remaining
        remaining = Waitlist.query.filter_by(event_id=event.id).filter(Waitlist.position > removed_pos).order_by(Waitlist.position.asc()).all()
        for item in remaining:
            item.position -= 1

    db.session.commit()

    create_notification(user.id, 'Spot Confirmed! 🎟️',
                        f'Your spot in {event.title} is confirmed! View your ticket.',
                        url_for('ticket', participant_id=new_participant.id))

    flash('Your spot has been confirmed! 🎉', 'success')
    return redirect(url_for('ticket', participant_id=new_participant.id))


@app.route('/api/waitlist/check-expired')
def check_expired_promotions():
    """Check for expired waitlist promotions and cascade to the next person.
    This can be called periodically (e.g., via cron) or on relevant page loads."""
    expired = WaitlistPromotion.query.filter_by(status='pending').filter(
        WaitlistPromotion.expires_at <= datetime.utcnow()
    ).all()

    for promo in expired:
        promo.status = 'expired'
        wl_entry = Waitlist.query.get(promo.waitlist_id)
        if wl_entry:
            create_notification(promo.user_id, 'Waitlist Offer Expired ⏰',
                                f'Your spot offer for {promo.event.title} has expired.',
                                url_for('event_detail', id=promo.event_id))
            db.session.delete(wl_entry)

    db.session.commit()

    # Now promote next for each affected event
    affected_events = set(p.event_id for p in expired)
    for event_id in affected_events:
        promote_next_waitlisted(event_id)

    return jsonify({'expired_count': len(expired)})


# ============================================================
#                     QR TICKET & CHECK-IN
# ============================================================

@app.route('/ticket/<int:participant_id>')
def ticket(participant_id):
    participant = Participant.query.get_or_404(participant_id)
    event = Event.query.get(participant.event_id)
    # Check if current user owns this ticket (for showing transfer button)
    is_owner = False
    if 'user_id' in session and participant.user_id == session['user_id']:
        is_owner = True
    return render_template('ticket.html', participant=participant, event=event, is_owner=is_owner)


@app.route('/ticket/<int:participant_id>/transfer', methods=['POST'])
@login_required
def transfer_ticket(participant_id):
    participant = Participant.query.get_or_404(participant_id)
    event = Event.query.get_or_404(participant.event_id)

    # Verify the current user owns this ticket
    if participant.user_id != session['user_id']:
        flash('You can only transfer your own tickets.', 'danger')
        return redirect(url_for('ticket', participant_id=participant_id))

    # Cannot transfer if already checked in
    if participant.checked_in:
        flash('Cannot transfer — you have already checked in.', 'danger')
        return redirect(url_for('ticket', participant_id=participant_id))

    recipient_email = request.form.get('recipient_email', '').strip().lower()
    if not recipient_email:
        flash('Please enter the recipient\'s email address.', 'danger')
        return redirect(url_for('ticket', participant_id=participant_id))

    # Find the recipient user on the platform
    recipient = User.query.filter(db.func.lower(User.email) == recipient_email).first()
    if not recipient:
        flash('No user found with that email address on SmartEvent.', 'danger')
        return redirect(url_for('ticket', participant_id=participant_id))

    if recipient.id == session['user_id']:
        flash('You cannot transfer a ticket to yourself.', 'warning')
        return redirect(url_for('ticket', participant_id=participant_id))

    # Check if recipient is already registered for this event
    if Participant.query.filter_by(event_id=event.id, user_id=recipient.id).first():
        flash(f'{recipient.username} is already registered for this event.', 'warning')
        return redirect(url_for('ticket', participant_id=participant_id))

    # Perform the transfer
    old_owner_name = participant.name
    old_owner_email = participant.email

    # Generate a new checkin code (invalidates old QR)
    new_checkin_code = str(uuid.uuid4())

    participant.user_id = recipient.id
    participant.name = recipient.username
    participant.email = recipient.email or recipient_email
    participant.checkin_code = new_checkin_code
    participant.checked_in = False
    participant.checked_in_at = None

    db.session.commit()

    # Notifications
    sender_user = User.query.get(session['user_id'])

    create_notification(
        recipient.id,
        'Ticket Transferred to You! 🎟️',
        f'{sender_user.username} transferred their ticket for {event.title} to you!',
        url_for('ticket', participant_id=participant.id)
    )

    create_notification(
        session['user_id'],
        'Ticket Transferred ✅',
        f'Your ticket for {event.title} has been transferred to {recipient.username}.',
        url_for('event_detail', id=event.id)
    )

    # Email to NEW owner
    try:
        html_body = f"""
        <div style="font-family: sans-serif; max-width: 600px; margin: auto;">
            <h2 style="color: #ff0f39;">🎟️ Ticket Transferred to You!</h2>
            <p>Hello <b>{recipient.username}</b>,</p>
            <p><strong>{sender_user.username}</strong> has transferred their ticket for <strong>{event.title}</strong> to you!</p>
            <ul>
                <li><b>Date:</b> {event.date.strftime('%B %d, %Y')}</li>
                <li><b>Time:</b> {event.time.strftime('%I:%M %p')}</li>
                <li><b>Location:</b> {event.location}</li>
            </ul>
            <div style="background: #f4f4f5; padding: 20px; border-radius: 8px; text-align: center; margin-top: 20px;">
                <p style="margin: 0; color: #71717a;">Your New Check-in ID</p>
                <h3 style="margin: 5px 0 0 0; letter-spacing: 2px;">{new_checkin_code[:12]}</h3>
            </div>
            <p style="margin-top: 15px; font-size: 12px; color: #71717a;">The previous QR code and check-in ID have been invalidated.</p>
        </div>
        """
        resend.Emails.send({
            "from": "SmartEvent <onboarding@resend.dev>",
            "to": [recipient.email or recipient_email],
            "subject": f"🎟️ Ticket Transferred: {event.title}",
            "html": html_body
        })
    except Exception as e:
        print(f"Transfer email to recipient error: {e}")

    # Email to OLD owner
    try:
        html_body = f"""
        <div style="font-family: sans-serif; max-width: 600px; margin: auto;">
            <h2 style="color: #ff0f39;">Ticket Transfer Confirmation</h2>
            <p>Hello <b>{old_owner_name}</b>,</p>
            <p>Your ticket for <strong>{event.title}</strong> has been successfully transferred to <strong>{recipient.username}</strong> ({recipient.email}).</p>
            <p>Your previous QR code and check-in ID are no longer valid.</p>
            <p style="margin-top: 20px; font-size: 12px; color: #71717a;">If you didn't authorize this transfer, please contact the event organizer immediately.</p>
        </div>
        """
        resend.Emails.send({
            "from": "SmartEvent <onboarding@resend.dev>",
            "to": [old_owner_email],
            "subject": f"Ticket Transferred: {event.title}",
            "html": html_body
        })
    except Exception as e:
        print(f"Transfer email to sender error: {e}")

    flash(f'Ticket successfully transferred to {recipient.username}! A new QR code has been generated.', 'success')
    return redirect(url_for('event_detail', id=event.id))


@app.route('/qr/<checkin_code>')
def generate_qr(checkin_code):
    try:
        import qrcode
        from io import BytesIO
        qr = qrcode.QRCode(version=1, box_size=10, border=4)
        checkin_url = request.host_url.rstrip('/') + url_for('checkin_page', code=checkin_code)
        qr.add_data(checkin_url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="#ff0f39", back_color="white")
        buf = BytesIO()
        img.save(buf, format='PNG')
        buf.seek(0)
        return send_file(buf, mimetype='image/png')
    except ImportError:
        # Fallback: return a placeholder
        return "QR library not installed", 500


@app.route('/checkin/<code>')
def checkin_page(code):
    participant = Participant.query.filter_by(checkin_code=code).first_or_404()
    event = Event.query.get(participant.event_id)
    return render_template('checkin.html', participant=participant, event=event)


@app.route('/checkin/<code>/confirm', methods=['POST'])
@login_required
@role_required('admin', 'organizer')
def confirm_checkin(code):
    participant = Participant.query.filter_by(checkin_code=code).first_or_404()
    if not participant.checked_in:
        participant.checked_in = True
        participant.checked_in_at = datetime.utcnow()
        db.session.commit()
        flash(f'{participant.name} has been checked in successfully!', 'success')
    else:
        flash(f'{participant.name} was already checked in.', 'warning')
    return redirect(url_for('checkin_page', code=code))


# ============================================================
#                     DASHBOARDS
# ============================================================

@app.route('/admin/dashboard')
@login_required
@role_required('admin')
def admin_dashboard():
    events = Event.query.order_by(Event.date).all()
    total_events = len(events)
    total_participants = Participant.query.count()
    upcoming_events = Event.query.filter(Event.date >= date.today()).count()
    total_checkins = Participant.query.filter_by(checked_in=True).count()

    # Chart data
    event_names = [e.title[:20] for e in events]
    event_participants = [e.participant_count for e in events]
    event_capacities = [e.capacity for e in events]

    # Registration trend (last 7 days)
    trend_labels = []
    trend_data = []
    for i in range(6, -1, -1):
        d = date.today() - timedelta(days=i)
        trend_labels.append(d.strftime('%b %d'))
        count = Participant.query.filter(
            db.func.date(Participant.registration_date) == d
        ).count()
        trend_data.append(count)

    # Category distribution
    cat_labels = []
    cat_data = []
    for cat in CATEGORIES:
        count = Event.query.filter_by(category=cat).count()
        if count > 0:
            cat_labels.append(cat)
            cat_data.append(count)

    return render_template('admin_dashboard.html', events=events,
                           total_events=total_events, total_participants=total_participants,
                           upcoming_events=upcoming_events, total_checkins=total_checkins,
                           event_names=event_names, event_participants=event_participants,
                           event_capacities=event_capacities,
                           trend_labels=trend_labels, trend_data=trend_data,
                           cat_labels=cat_labels, cat_data=cat_data)


@app.route('/admin/stream')
@login_required
@role_required('admin')
def admin_stream():
    import time as _time

    def generate():
        while True:
            with app.app_context():
                events = Event.query.order_by(Event.date).all()
                total_events = len(events)
                total_participants = Participant.query.count()
                upcoming_events = Event.query.filter(Event.date >= date.today()).count()
                total_checkins = Participant.query.filter_by(checked_in=True).count()

                events_data = []
                for e in events:
                    p_count = e.participant_count
                    c_count = Participant.query.filter_by(event_id=e.id, checked_in=True).count()
                    fill = min(100, round((p_count / e.capacity) * 100)) if e.capacity > 0 else 0
                    events_data.append({
                        'id': e.id,
                        'participant_count': p_count,
                        'checkin_count': c_count,
                        'capacity': e.capacity,
                        'fill_percentage': fill
                    })

                payload = json.dumps({
                    'total_events': total_events,
                    'total_participants': total_participants,
                    'upcoming_events': upcoming_events,
                    'total_checkins': total_checkins,
                    'events': events_data
                })

                yield f"data: {payload}\n\n"
            _time.sleep(3)

    return Response(generate(), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no', 'Connection': 'keep-alive'})


@app.route('/organizer/dashboard')
@login_required
@role_required('organizer')
def organizer_dashboard():
    events = Event.query.filter_by(host_id=session['user_id']).order_by(Event.date).all()
    total_events = len(events)
    total_participants = sum(e.participant_count for e in events)
    upcoming = sum(1 for e in events if e.date >= date.today())

    return render_template('organizer_dashboard.html', events=events,
                           total_events=total_events, total_participants=total_participants,
                           upcoming_events=upcoming, today=date.today())


@app.route('/api/events/map')
def events_map_data():
    events = Event.query.filter(Event.date >= date.today(), Event.latitude.isnot(None), Event.longitude.isnot(None)).all()
    data = []
    for e in events:
        data.append({
            'id': e.id,
            'title': e.title,
            'category': e.category,
            'date': e.date.strftime('%b %d, %Y'),
            'time': e.time.strftime('%I:%M %p'),
            'location': e.location,
            'lat': e.latitude,
            'lng': e.longitude,
            'spots_left': e.spots_left if e.capacity > 0 else -1,
            'fill_pct': e.fill_percentage,
            'url': url_for('event_detail', id=e.id)
        })
    return jsonify(data)


# ============================================================
#                     EVENT CRUD
# ============================================================

@app.route('/event/new', methods=['GET', 'POST'])
@login_required
@role_required('admin', 'organizer')
def new_event():
    if request.method == 'POST':
        title = request.form['title']
        description = request.form['description']
        date_str = request.form['date']
        time_str = request.form['time']
        location = request.form['location']
        capacity = request.form['capacity']
        category = request.form.get('category', 'General')
        is_featured = 'is_featured' in request.form

        date_obj = datetime.strptime(date_str, '%Y-%m-%d').date()
        time_obj = datetime.strptime(time_str, '%H:%M').time()

        event = Event(title=title, description=description, date=date_obj,
                      time=time_obj, location=location, capacity=int(capacity),
                      category=category, is_featured=is_featured, host_id=session['user_id'],
                      latitude=float(request.form.get('latitude') or 0) if request.form.get('latitude') else None,
                      longitude=float(request.form.get('longitude') or 0) if request.form.get('longitude') else None)
        db.session.add(event)
        db.session.flush()  # Get event.id before commit

        # Parse ticket types from dynamic form
        tt_names = request.form.getlist('tt_name[]')
        tt_capacities = request.form.getlist('tt_capacity[]')
        tt_prices = request.form.getlist('tt_price[]')
        tt_deadlines = request.form.getlist('tt_deadline[]')

        for i in range(len(tt_names)):
            if tt_names[i].strip():
                deadline = None
                if i < len(tt_deadlines) and tt_deadlines[i]:
                    try:
                        deadline = datetime.strptime(tt_deadlines[i], '%Y-%m-%dT%H:%M')
                    except ValueError:
                        pass
                tt = TicketType(
                    event_id=event.id,
                    name=tt_names[i].strip(),
                    capacity=int(tt_capacities[i]) if i < len(tt_capacities) and tt_capacities[i] else 0,
                    price=float(tt_prices[i]) if i < len(tt_prices) and tt_prices[i] else 0.0,
                    sales_deadline=deadline
                )
                db.session.add(tt)

        db.session.commit()
        flash('Event created successfully!', 'success')

        if session.get('role') == 'admin':
            return redirect(url_for('admin_dashboard'))
        return redirect(url_for('organizer_dashboard'))

    return render_template('event_form.html', event=None, categories=CATEGORIES)


@app.route('/event/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@role_required('admin', 'organizer')
def edit_event(id):
    event = Event.query.get_or_404(id)

    if session.get('role') != 'admin' and event.host_id != session.get('user_id'):
        flash('You do not have permission to edit this event.', 'danger')
        return redirect(url_for('index'))

    if request.method == 'POST':
        event.title = request.form['title']
        event.description = request.form['description']
        event.date = datetime.strptime(request.form['date'], '%Y-%m-%d').date()
        event.time = datetime.strptime(request.form['time'], '%H:%M').time()
        event.location = request.form['location']
        event.capacity = int(request.form['capacity'])
        event.category = request.form.get('category', 'General')
        event.is_featured = 'is_featured' in request.form
        event.latitude = float(request.form.get('latitude') or 0) if request.form.get('latitude') else None
        event.longitude = float(request.form.get('longitude') or 0) if request.form.get('longitude') else None

        # Sync ticket types: delete existing and re-add
        TicketType.query.filter_by(event_id=event.id).delete()
        tt_names = request.form.getlist('tt_name[]')
        tt_capacities = request.form.getlist('tt_capacity[]')
        tt_prices = request.form.getlist('tt_price[]')
        tt_deadlines = request.form.getlist('tt_deadline[]')

        for i in range(len(tt_names)):
            if tt_names[i].strip():
                deadline = None
                if i < len(tt_deadlines) and tt_deadlines[i]:
                    try:
                        deadline = datetime.strptime(tt_deadlines[i], '%Y-%m-%dT%H:%M')
                    except ValueError:
                        pass
                tt = TicketType(
                    event_id=event.id,
                    name=tt_names[i].strip(),
                    capacity=int(tt_capacities[i]) if i < len(tt_capacities) and tt_capacities[i] else 0,
                    price=float(tt_prices[i]) if i < len(tt_prices) and tt_prices[i] else 0.0,
                    sales_deadline=deadline
                )
                db.session.add(tt)

        db.session.commit()
        flash('Event updated successfully!', 'success')
        if session.get('role') == 'admin':
            return redirect(url_for('admin_dashboard'))
        return redirect(url_for('organizer_dashboard'))

    return render_template('event_form.html', event=event, categories=CATEGORIES)


@app.route('/event/<int:id>/delete', methods=['POST'])
@login_required
@role_required('admin', 'organizer')
def delete_event(id):
    event = Event.query.get_or_404(id)

    if session.get('role') != 'admin' and event.host_id != session.get('user_id'):
        flash('You do not have permission to delete this event.', 'danger')
        return redirect(url_for('index'))

    db.session.delete(event)
    db.session.commit()
    flash('Event deleted successfully!', 'success')
    if session.get('role') == 'admin':
        return redirect(url_for('admin_dashboard'))
    return redirect(url_for('organizer_dashboard'))


@app.route('/event/<int:id>/participants')
@login_required
@role_required('admin', 'organizer')
def event_participants(id):
    event = Event.query.get_or_404(id)

    if session.get('role') != 'admin' and event.host_id != session.get('user_id'):
        flash('You do not have permission to view this event.', 'danger')
        return redirect(url_for('index'))

    participants = Participant.query.filter_by(event_id=id).order_by(Participant.registration_date.desc()).all()
    checked_in_count = sum(1 for p in participants if p.checked_in)

    # Auto-generate report for past events
    report = None
    if event.date < date.today():
        report = generate_event_report(id)

    return render_template('admin_participants.html', event=event, participants=participants,
                           checked_in_count=checked_in_count, report=report, today=date.today())


@app.route('/event/<int:id>/report')
@login_required
@role_required('admin', 'organizer')
def event_report(id):
    event = Event.query.get_or_404(id)
    if session.get('role') != 'admin' and event.host_id != session.get('user_id'):
        flash('Unauthorized.', 'danger')
        return redirect(url_for('index'))

    if event.date >= date.today():
        flash('Reports are only available after an event has ended.', 'warning')
        return redirect(url_for('event_participants', id=id))

    report = generate_event_report(id)
    return redirect(url_for('event_participants', id=id))


# ============================================================
#                     CSV EXPORT
# ============================================================

@app.route('/event/<int:id>/export')
@login_required
@role_required('admin', 'organizer')
def export_participants(id):
    event = Event.query.get_or_404(id)
    participants = Participant.query.filter_by(event_id=id).all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Name', 'Email', 'Phone', 'Registration Date', 'Checked In', 'Check-in Time'])

    for p in participants:
        writer.writerow([
            p.name, p.email, p.phone,
            p.registration_date.strftime('%Y-%m-%d %H:%M'),
            'Yes' if p.checked_in else 'No',
            p.checked_in_at.strftime('%Y-%m-%d %H:%M') if p.checked_in_at else 'N/A'
        ])

    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment; filename={event.title}_participants.csv'}
    )


# ============================================================
#                     PARTICIPANT DASHBOARD
# ============================================================

@app.route('/my-events')
@login_required
def my_events():
    registrations = Participant.query.filter_by(user_id=session['user_id']).all()
    upcoming_regs = []
    past_regs = []

    for reg in registrations:
        event = Event.query.get(reg.event_id)
        if event:
            reg.event_obj = event
            if event.date >= date.today():
                upcoming_regs.append(reg)
            else:
                past_regs.append(reg)

    bookmarks = Bookmark.query.filter_by(user_id=session['user_id']).all()
    bookmarked_events = [Event.query.get(b.event_id) for b in bookmarks]
    bookmarked_events = [e for e in bookmarked_events if e is not None]

    return render_template('my_events.html', upcoming_regs=upcoming_regs, past_regs=past_regs,
                           bookmarked_events=bookmarked_events)


# ============================================================
#                     BOOKMARKS
# ============================================================

@app.route('/bookmark/<int:event_id>', methods=['POST'])
@login_required
def toggle_bookmark(event_id):
    existing = Bookmark.query.filter_by(user_id=session['user_id'], event_id=event_id).first()
    if existing:
        db.session.delete(existing)
        db.session.commit()
        return jsonify({'status': 'removed'})
    else:
        bookmark = Bookmark(user_id=session['user_id'], event_id=event_id)
        db.session.add(bookmark)
        db.session.commit()
        return jsonify({'status': 'added'})


# ============================================================
#                     FEEDBACK & RATINGS
# ============================================================

@app.route('/event/<int:id>/feedback', methods=['GET', 'POST'])
@login_required
def event_feedback(id):
    event = Event.query.get_or_404(id)

    if request.method == 'POST':
        rating = int(request.form['rating'])
        comment = request.form.get('comment', '')

        existing = Feedback.query.filter_by(user_id=session['user_id'], event_id=id).first()
        if existing:
            existing.rating = rating
            existing.comment = comment
        else:
            fb = Feedback(rating=rating, comment=comment, user_id=session['user_id'], event_id=id)
            db.session.add(fb)

        db.session.commit()
        flash('Thank you for your feedback!', 'success')
        return redirect(url_for('event_detail', id=id))

    feedbacks = Feedback.query.filter_by(event_id=id).order_by(Feedback.created_at.desc()).all()
    user_feedback = Feedback.query.filter_by(user_id=session['user_id'], event_id=id).first()
    return render_template('feedback.html', event=event, feedbacks=feedbacks, user_feedback=user_feedback)


# ============================================================
#                     NOTIFICATIONS
# ============================================================

@app.route('/api/notifications')
@login_required
def get_notifications():
    notifs = Notification.query.filter_by(user_id=session['user_id']).order_by(Notification.created_at.desc()).limit(20).all()
    return jsonify([{
        'id': n.id,
        'title': n.title,
        'message': n.message,
        'link': n.link,
        'is_read': n.is_read,
        'time': n.created_at.strftime('%b %d, %H:%M')
    } for n in notifs])


@app.route('/api/notifications/read', methods=['POST'])
@login_required
def mark_notifications_read():
    Notification.query.filter_by(user_id=session['user_id'], is_read=False).update({'is_read': True})
    db.session.commit()
    return jsonify({'status': 'ok'})


# ============================================================
#                     CHAT
# ============================================================

@app.route('/chat')
@login_required
def chat_board():
    events = Event.query.all()
    return render_template('chat.html', events=events)


@app.route('/api/messages/<int:event_id>')
@login_required
def get_messages(event_id):
    messages = ChatMessage.query.filter_by(event_id=event_id).order_by(ChatMessage.timestamp.asc()).all()
    return jsonify([{
        'id': m.id,
        'content': m.content,
        'username': m.user.username,
        'timestamp': m.timestamp.strftime('%H:%M'),
        'user_id': m.user_id,
        'avatar_color': m.user.avatar_color or '#ff0f39'
    } for m in messages])


@app.route('/api/send_message', methods=['POST'])
@login_required
def send_message():
    data = request.json
    event_id = data.get('event_id')
    content = data.get('content')

    if not event_id or not content:
        return jsonify({'error': 'Missing data'}), 400

    new_msg = ChatMessage(content=content, event_id=event_id, user_id=session['user_id'])
    db.session.add(new_msg)
    db.session.commit()

    return jsonify({'status': 'sent'})


# ============================================================
#                     ANALYTICS API
# ============================================================

@app.route('/api/analytics')
@login_required
@role_required('admin')
def analytics_api():
    total_events = Event.query.count()
    total_participants = Participant.query.count()
    total_users = User.query.count()
    avg_rating = db.session.query(db.func.avg(Feedback.rating)).scalar() or 0

    return jsonify({
        'total_events': total_events,
        'total_participants': total_participants,
        'total_users': total_users,
        'avg_rating': round(float(avg_rating), 1)
    })


# ============================================================
#                     AI ASSISTANT (GEMINI)
# ============================================================

@app.route('/ai-assistant')
@login_required
def ai_assistant():
    return render_template('ai_assistant.html')

@app.route('/api/ai-chat', methods=['POST'])
@login_required
def ai_chat():
    data = request.json
    user_message = data.get('message', '')
    
    # Get live events context
    events = Event.query.filter(Event.date >= date.today()).all()
    events_data = []
    for e in events:
        events_data.append(f"ID: {e.id} | Title: {e.title} | Category: {e.category} | Date: {e.date} | Description: {e.description}")
    events_context = "\n".join(events_data)
    
    system_prompt = f"""You are the SmartEvent AI Guide, a helpful event concierge.
Current live upcoming events on the platform:
{events_context}

The user will ask you questions. Respond nicely. If you recommend specific events from the list above, output their exact numerical IDs in an array.
Your response MUST be in pure JSON format with two keys:
1. "response": "Your conversational text response to the user (use HTML like <br> instead of \\n)"
2. "events": [array of integer IDs you recommend, empty if none]
Do NOT wrap the JSON in markdown code blocks like ```json. Just return the raw JSON object."""
    
    try:
        response = _gemini_client.models.generate_content(
            model='gemini-2.5-flash-lite',
            contents=system_prompt + "\n\nUser Message: " + user_message
        )
        
        resp_text = response.text.strip()
        if resp_text.startswith("```json"):
            resp_text = resp_text[7:]
            if resp_text.endswith("```"):
                resp_text = resp_text[:-3]
        elif resp_text.startswith("```"):
            resp_text = resp_text[3:]
            if resp_text.endswith("```"):
                resp_text = resp_text[:-3]
            
        data = json.loads(resp_text)
        
        # Fetch actual event objects to send to frontend
        recommended_events = []
        if 'events' in data and isinstance(data['events'], list):
            for eid in data['events']:
                e = Event.query.get(eid)
                if e:
                    recommended_events.append({
                        'id': e.id,
                        'title': e.title,
                        'category': e.category,
                        'date': e.date.strftime('%b %d, %Y')
                    })
                    
        return jsonify({
            'response': data.get('response', "Hello!"),
            'events': recommended_events
        })
    except Exception as e:
        error_msg = str(e)
        if "429" in error_msg or "RESOURCE_EXHAUSTED" in error_msg:
            friendly_msg = "I'm receiving too many requests right now! Please wait about 30 seconds and try asking me again."
            return jsonify({'error': friendly_msg})
            
        print(f"API Error: {error_msg}")
        return jsonify({'error': f"API Error: {error_msg}"})


# ============================================================
#                     EVENT COMMUNITY CHAT
# ============================================================

@app.route('/event/<int:id>/chat')
@login_required
def event_chat(id):
    event = Event.query.get_or_404(id)
    
    # Verify authorization: Must be admin or a registered participant
    if session.get('role') != 'admin':
        is_registered = Participant.query.filter_by(event_id=id, user_id=session['user_id']).first()
        if not is_registered and event.host_id != session['user_id']:
            flash('You must be registered for this event to access the community chat.', 'danger')
            return redirect(url_for('event_detail', id=id))
            
    participants_count = Participant.query.filter_by(event_id=id).count()
    return render_template('event_chat.html', event=event, participants=participants_count)

@app.route('/api/event/<int:id>/chat/send', methods=['POST'])
@login_required
def chat_send(id):
    data = request.json
    content = data.get('content', '').strip()
    if not content:
        return jsonify({'error': 'Message cannot be empty'}), 400
        
    msg = ChatMessage(
        content=content,
        user_id=session['user_id'],
        event_id=id
    )
    db.session.add(msg)
    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/event/<int:id>/chat/messages')
@login_required
def chat_messages(id):
    last_id = request.args.get('last_id', 0, type=int)
    
    messages = ChatMessage.query.filter(
        ChatMessage.event_id == id,
        ChatMessage.id > last_id
    ).order_by(ChatMessage.timestamp.asc()).all()
    
    output = []
    for msg in messages:
        output.append({
            'id': msg.id,
            'content': msg.content,
            'time': msg.timestamp.strftime('%I:%M %p'),
            'user_id': msg.user_id,
            'username': msg.user.username,
            'avatar_color': msg.user.avatar_color
        })
        
    return jsonify({'messages': output})


# ============================================================
#                     USER DASHBOARD
# ============================================================

@app.route('/dashboard')
@login_required
def user_dashboard():
    if session.get('role') == 'admin':
        return redirect(url_for('admin_dashboard'))
        
    user_id = session['user_id']
    all_registrations = Participant.query.filter_by(user_id=user_id).all()
    
    today = date.today()
    upcoming_tickets = []
    past_tickets = []
    
    for p in all_registrations:
        if p.checked_in or p.event.date < today:
            past_tickets.append(p)
        else:
            upcoming_tickets.append(p)
            
    # Sort upcoming by closest date
    upcoming_tickets.sort(key=lambda x: x.event.date)
    # Sort past by most recent
    past_tickets.sort(key=lambda x: x.event.date, reverse=True)
    
    return render_template('user_dashboard.html', 
                           upcoming=upcoming_tickets, 
                           past=past_tickets)


# ============================================================
#                     AI RECOMMENDATIONS
# ============================================================

@app.route('/api/recommendations')
@login_required
def recommendations():
    user_id = session['user_id']

    # Gather user's registration history
    registered_participations = Participant.query.filter_by(user_id=user_id).all()
    registered_event_ids = set(p.event_id for p in registered_participations)
    registered_events = [Event.query.get(eid) for eid in registered_event_ids]
    registered_events = [e for e in registered_events if e]

    # Gather user's bookmarked events
    bookmarks = Bookmark.query.filter_by(user_id=user_id).all()
    bookmarked_events = [Event.query.get(b.event_id) for b in bookmarks]
    bookmarked_events = [e for e in bookmarked_events if e]

    # Build user interest context
    interest_lines = []
    for e in registered_events:
        interest_lines.append(f"[Registered] {e.title} | Category: {e.category} | {e.description[:100]}")
    for e in bookmarked_events:
        if e.id not in registered_event_ids:
            interest_lines.append(f"[Bookmarked] {e.title} | Category: {e.category} | {e.description[:100]}")

    user_interest_context = "\n".join(interest_lines) if interest_lines else "No registrations or bookmarks yet — recommend popular upcoming events."

    # Get upcoming events the user hasn't registered for
    upcoming = Event.query.filter(Event.date >= date.today()).all()
    candidate_events = [e for e in upcoming if e.id not in registered_event_ids]

    if not candidate_events:
        return jsonify({'response': 'You have already registered for all upcoming events!', 'events': []})

    candidates_context = "\n".join(
        f"ID: {e.id} | Title: {e.title} | Category: {e.category} | Date: {e.date} | Location: {e.location} | Description: {e.description[:120]}"
        for e in candidate_events
    )

    prompt = f"""You are the SmartEvent recommendation engine.

The user has shown interest in these events:
{user_interest_context}

Here are the upcoming events the user has NOT registered for:
{candidates_context}

Based on the user's interests, recommend the top events (up to 5) they would enjoy most. 
Your response MUST be in pure JSON format with two keys:
1. "response": "A short, friendly explanation of why you recommend these (use HTML like <br> for line breaks)"
2. "events": [array of integer event IDs from the list above, ordered by best match first]
Do NOT wrap the JSON in markdown code blocks. Just return the raw JSON object."""

    if not _gemini_client:
        return jsonify({'error': 'AI service not configured'}), 500

    try:
        response = _gemini_client.models.generate_content(
            model='gemini-2.5-flash-lite',
            contents=prompt
        )

        resp_text = response.text.strip()
        if resp_text.startswith("```json"):
            resp_text = resp_text[7:]
            if resp_text.endswith("```"):
                resp_text = resp_text[:-3]
        elif resp_text.startswith("```"):
            resp_text = resp_text[3:]
            if resp_text.endswith("```"):
                resp_text = resp_text[:-3]

        data = json.loads(resp_text)

        recommended_events = []
        if 'events' in data and isinstance(data['events'], list):
            for eid in data['events']:
                e = Event.query.get(eid)
                if e and e.id not in registered_event_ids:
                    recommended_events.append({
                        'id': e.id,
                        'title': e.title,
                        'category': e.category,
                        'date': e.date.strftime('%b %d, %Y'),
                        'time': e.time.strftime('%I:%M %p'),
                        'location': e.location,
                        'spots_left': e.spots_left if e.spots_left != float('inf') else 'Unlimited',
                        'fill_percentage': e.fill_percentage
                    })

        return jsonify({
            'response': data.get('response', 'Here are some events you might like!'),
            'events': recommended_events
        })
    except Exception as e:
        error_msg = str(e)
        if "429" in error_msg or "RESOURCE_EXHAUSTED" in error_msg:
            return jsonify({'error': 'AI is busy right now. Please refresh in a moment.'})
        print(f"Recommendation API Error: {error_msg}")
        return jsonify({'error': f'Could not generate recommendations: {error_msg}'})


# ============================================================
#                     ADMIN CHECK-IN
# ============================================================

@app.route('/admin/event/<int:id>/checkin')
@login_required
def admin_checkin(id):
    if session.get('role') != 'admin':
        flash('Unauthorized Access', 'danger')
        return redirect(url_for('index'))
        
    event = Event.query.get_or_404(id)
    attended_list = Participant.query.filter_by(event_id=id, checked_in=True).order_by(Participant.checked_in_at.desc()).all()
    
    return render_template('admin_checkin.html', event=event, attended_list=attended_list)

@app.route('/admin/event/<int:id>/checkin/process', methods=['POST'])
@login_required
def process_checkin(id):
    if session.get('role') != 'admin':
        return jsonify({'error': 'Unauthorized'}), 403
        
    code = request.form.get('code', '').strip()
    if not code:
        flash('Check-in ID is required.', 'danger')
        return redirect(url_for('admin_checkin', id=id))
        
    participant = Participant.query.filter_by(checkin_code=code, event_id=id).first()
    
    if not participant:
        flash('Invalid Check-in ID for this event.', 'danger')
    elif participant.checked_in:
        flash(f'Already Checked-in! {participant.name} scanned at {participant.checked_in_at.strftime("%I:%M %p")}', 'warning')
    else:
        participant.checked_in = True
        participant.checked_in_at = datetime.utcnow()
        db.session.commit()
        flash(f'Success! {participant.name} has been verified and marked as attended.', 'success')
        
    return redirect(url_for('admin_checkin', id=id))


# ============================================================
#                     CALENDAR EXPORT (.ics)
# ============================================================

@app.route('/event/<int:id>/calendar')
def event_calendar(id):
    from icalendar import Calendar, Event as CalEvent, vText
    import pytz

    event = Event.query.get_or_404(id)

    cal = Calendar()
    cal.add('prodid', '-//SmartEvent//smartevent.app//EN')
    cal.add('version', '2.0')
    cal.add('calscale', 'GREGORIAN')
    cal.add('method', 'PUBLISH')

    cal_event = CalEvent()
    cal_event.add('summary', event.title)
    cal_event.add('description', event.description)
    cal_event.add('location', vText(event.location))

    # Combine date + time into a datetime; default to 2-hour duration
    start_dt = datetime.combine(event.date, event.time)
    end_dt = start_dt + timedelta(hours=2)

    cal_event.add('dtstart', start_dt)
    cal_event.add('dtend', end_dt)
    cal_event.add('dtstamp', datetime.utcnow())
    cal_event.add('uid', f'event-{event.id}@smartevent.app')

    cal.add_component(cal_event)

    response = Response(cal.to_ical(), mimetype='text/calendar')
    safe_title = event.title.replace(' ', '_').replace('"', '')
    response.headers['Content-Disposition'] = f'attachment; filename="{safe_title}.ics"'
    return response


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
