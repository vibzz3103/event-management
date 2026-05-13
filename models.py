from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
import uuid

db = SQLAlchemy()


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='participant')
    avatar_color = db.Column(db.String(7), default='#ff0f39')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    hosted_events = db.relationship('Event', backref='host', lazy=True)
    bookmarks = db.relationship('Bookmark', backref='user', lazy=True, cascade="all, delete-orphan")


class Event(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=False)
    date = db.Column(db.Date, nullable=False)
    time = db.Column(db.Time, nullable=False)
    location = db.Column(db.String(200), nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    category = db.Column(db.String(50), nullable=False, default='General')
    image_url = db.Column(db.String(500), nullable=True)
    is_featured = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(20), default='upcoming')  # upcoming, ongoing, completed, cancelled
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    host_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    participants = db.relationship('Participant', backref='event', lazy=True, cascade="all, delete-orphan")
    feedbacks = db.relationship('Feedback', backref='event', lazy=True, cascade="all, delete-orphan")
    bookmarks = db.relationship('Bookmark', backref='event', lazy=True, cascade="all, delete-orphan")

    @property
    def participant_count(self):
        return Participant.query.filter_by(event_id=self.id).count()

    @property
    def average_rating(self):
        feedbacks = Feedback.query.filter_by(event_id=self.id).all()
        if not feedbacks:
            return 0
        return round(sum(f.rating for f in feedbacks) / len(feedbacks), 1)

    @property
    def spots_left(self):
        if self.capacity <= 0:
            return float('inf')
        return max(0, self.capacity - self.participant_count)

    @property
    def fill_percentage(self):
        if self.capacity <= 0:
            return 0
        return min(100, round((self.participant_count / self.capacity) * 100))


class TicketType(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False)
    name = db.Column(db.String(50), nullable=False)  # e.g. General, VIP, Early Bird
    capacity = db.Column(db.Integer, nullable=False, default=0)  # 0 = unlimited
    price = db.Column(db.Float, nullable=False, default=0.0)  # 0 = free
    sales_deadline = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    event = db.relationship('Event', backref=db.backref('ticket_types', lazy=True, cascade='all, delete-orphan'))

    @property
    def sold_count(self):
        return Participant.query.filter_by(ticket_type_id=self.id).count()

    @property
    def spots_left(self):
        if self.capacity <= 0:
            return float('inf')
        return max(0, self.capacity - self.sold_count)

    @property
    def is_sold_out(self):
        if self.capacity <= 0:
            return False
        return self.sold_count >= self.capacity

    @property
    def is_on_sale(self):
        if self.sales_deadline is None:
            return True
        return datetime.utcnow() <= self.sales_deadline


class Participant(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    ticket_type_id = db.Column(db.Integer, db.ForeignKey('ticket_type.id'), nullable=True)
    registration_date = db.Column(db.DateTime, default=datetime.utcnow)

    # QR / Check-in fields
    checkin_code = db.Column(db.String(36), unique=True, default=lambda: str(uuid.uuid4()))
    checked_in = db.Column(db.Boolean, default=False)
    checked_in_at = db.Column(db.DateTime, nullable=True)

    ticket_type = db.relationship('TicketType', backref=db.backref('participants', lazy=True))


class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    content = db.Column(db.Text, nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False)

    user = db.relationship('User', backref=db.backref('messages', lazy=True, cascade="all, delete-orphan"))
    event = db.relationship('Event', backref=db.backref('messages', lazy=True, cascade="all, delete-orphan"))


class Feedback(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    rating = db.Column(db.Integer, nullable=False)  # 1-5
    comment = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False)

    user = db.relationship('User', backref=db.backref('feedbacks', lazy=True))


class Bookmark(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint('user_id', 'event_id', name='unique_bookmark'),)


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)
    link = db.Column(db.String(500), nullable=True)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('notifications', lazy=True))


class Waitlist(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False)
    joined_at = db.Column(db.DateTime, default=datetime.utcnow)
    position = db.Column(db.Integer, nullable=False)

    user = db.relationship('User', backref=db.backref('waitlist_entries', lazy=True))
    event = db.relationship('Event', backref=db.backref('waitlist_entries', lazy=True, cascade="all, delete-orphan"))

    __table_args__ = (db.UniqueConstraint('user_id', 'event_id', name='unique_waitlist_entry'),)


class WaitlistPromotion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    waitlist_id = db.Column(db.Integer, db.ForeignKey('waitlist.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False)
    token = db.Column(db.String(64), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(20), default='pending')  # pending, confirmed, expired, skipped

    waitlist = db.relationship('Waitlist', backref=db.backref('promotion', uselist=False))
    user = db.relationship('User', backref=db.backref('waitlist_promotions', lazy=True))
    event = db.relationship('Event', backref=db.backref('waitlist_promotions', lazy=True))


class EventReport(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), unique=True, nullable=False)
    total_registrations = db.Column(db.Integer, default=0)
    total_checkins = db.Column(db.Integer, default=0)
    attendance_rate = db.Column(db.Float, default=0.0)
    average_rating = db.Column(db.Float, default=0.0)
    total_reviews = db.Column(db.Integer, default=0)
    sentiment = db.Column(db.String(50), nullable=True)  # positive, mixed, negative
    ai_summary = db.Column(db.Text, nullable=True)
    report_html = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    event = db.relationship('Event', backref=db.backref('report', uselist=False))

