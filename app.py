import os
import re
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-production')
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', 'sqlite:///watchlist.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'

# --- Word blocklist (simple moderation) ---
BLOCKED_WORDS = ['slur1', 'slur2', 'slur3']  # replace with actual slurs if needed

def contains_blocked(text):
    text_lower = text.lower()
    for word in BLOCKED_WORDS:
        if word in text_lower:
            return True
    return False

# --- Models ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    posts = db.relationship('Post', backref='author', lazy='dynamic')
    comments = db.relationship('Comment', backref='author', lazy='dynamic')
    votes = db.relationship('Vote', backref='voter', lazy='dynamic')

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Post(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=True)
    media_type = db.Column(db.String(20), nullable=False)  # movie, show, game
    status = db.Column(db.String(20), default='to_watch')  # to_watch, watching, finished
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    comments = db.relationship('Comment', backref='post', lazy='dynamic', cascade='all, delete-orphan')
    votes = db.relationship('Vote', backref='post', lazy='dynamic', cascade='all, delete-orphan')

    def vote_count(self):
        return self.votes.count()

    def comment_count(self):
        return self.comments.count()

class Comment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    content = db.Column(db.Text, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey('post.id'), nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey('comment.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    replies = db.relationship('Comment', backref=db.backref('parent', remote_side=[id]), lazy='dynamic')

class Vote(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey('post.id'), nullable=False)
    __table_args__ = (db.UniqueConstraint('user_id', 'post_id', name='unique_vote'),)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# --- Routes ---
@app.route('/')
def index():
    posts = Post.query.order_by(Post.created_at.desc()).all()
    return render_template('feed.html', posts=posts)

@app.route('/post/<int:post_id>')
def post_detail(post_id):
    post = Post.query.get_or_404(post_id)
    comments = Comment.query.filter_by(post_id=post_id, parent_id=None).order_by(Comment.created_at.asc()).all()
    return render_template('post.html', post=post, comments=comments)

@app.route('/post/new', methods=['GET', 'POST'])
@login_required
def new_post():
    if request.method == 'POST':
        title = request.form['title'].strip()
        description = request.form.get('description', '').strip()
        media_type = request.form['media_type']
        if not title:
            flash('Title is required.')
            return redirect(url_for('new_post'))
        if contains_blocked(title) or contains_blocked(description):
            flash('Your post contains inappropriate language.')
            return redirect(url_for('new_post'))
        post = Post(title=title, description=description, media_type=media_type, author=current_user)
        db.session.add(post)
        db.session.commit()
        flash('Post created!')
        return redirect(url_for('index'))
    return render_template('new_post.html')

@app.route('/post/<int:post_id>/comment', methods=['POST'])
@login_required
def add_comment(post_id):
    post = Post.query.get_or_404(post_id)
    content = request.form['content'].strip()
    parent_id = request.form.get('parent_id', None, type=int)
    if not content:
        flash('Comment cannot be empty.')
        return redirect(url_for('post_detail', post_id=post_id))
    if contains_blocked(content):
        flash('Your comment contains inappropriate language.')
        return redirect(url_for('post_detail', post_id=post_id))
    comment = Comment(content=content, author=current_user, post=post, parent_id=parent_id)
    db.session.add(comment)
    db.session.commit()
    flash('Comment added!')
    return redirect(url_for('post_detail', post_id=post_id))

@app.route('/post/<int:post_id>/vote', methods=['POST'])
@login_required
def toggle_vote(post_id):
    post = Post.query.get_or_404(post_id)
    existing_vote = Vote.query.filter_by(user_id=current_user.id, post_id=post_id).first()
    if existing_vote:
        db.session.delete(existing_vote)
        db.session.commit()
        flash('Unvoted.')
    else:
        vote = Vote(user_id=current_user.id, post_id=post_id)
        db.session.add(vote)
        db.session.commit()
        flash('Voted!')
    return redirect(url_for('post_detail', post_id=post_id))

@app.route('/post/<int:post_id>/finish', methods=['POST'])
@login_required
def mark_finished(post_id):
    post = Post.query.get_or_404(post_id)
    if post.status != 'finished':
        post.status = 'finished'
        db.session.commit()
        flash('Marked as finished!')
    else:
        flash('Already finished.')
    return redirect(url_for('post_detail', post_id=post_id))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user)
            flash('Logged in successfully.')
            return redirect(url_for('index'))
        flash('Invalid username or password.')
    return render_template('auth.html', action='login')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        confirm = request.form['confirm_password']
        if not username or not password:
            flash('Username and password required.')
            return redirect(url_for('register'))
        if password != confirm:
            flash('Passwords do not match.')
            return redirect(url_for('register'))
        if User.query.filter_by(username=username).first():
            flash('Username already taken.')
            return redirect(url_for('register'))
        if contains_blocked(username):
            flash('Username contains inappropriate language.')
            return redirect(url_for('register'))
        user = User(username=username)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        flash('Account created! You can now log in.')
        return redirect(url_for('login'))
    return render_template('auth.html', action='register')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('Logged out.')
    return redirect(url_for('index'))

# --- API endpoint for real-time polling (optional) ---
@app.route('/api/posts')
def api_posts():
    posts = Post.query.order_by(Post.created_at.desc()).all()
    data = []
    for p in posts:
        data.append({
            'id': p.id,
            'title': p.title,
            'description': p.description,
            'media_type': p.media_type,
            'status': p.status,
            'author': p.author.username,
            'vote_count': p.vote_count(),
            'comment_count': p.comment_count(),
            'created_at': p.created_at.isoformat()
        })
    return jsonify(data)

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True)
# recheck this
# nudge
