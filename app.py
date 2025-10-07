import logging
import os
from flask import Flask, request, jsonify
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
import sys
from sqlalchemy.sql import text

# ============================================
# IMPORTAR OpenTelemetry
# ============================================
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

app = Flask(__name__)

# Configuração do PostgreSQL via variáveis de ambiente
DB_USER = os.getenv('POSTGRES_USER')
DB_PASSWORD = os.getenv('POSTGRES_PASSWORD')
DB_HOST = os.getenv('POSTGRES_HOST')
DB_PORT = os.getenv('POSTGRES_PORT')
DB_NAME = os.getenv('POSTGRES_DB')

DATABASE_URL = f'postgresql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}'

app.config['SQLALCHEMY_DATABASE_URI'] = DATABASE_URL
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('app.log'),
        logging.StreamHandler(sys.stdout)
    ]
)

logger = logging.getLogger(__name__)
logger.info(f"Database configuration: Host={DB_HOST}, Port={DB_PORT}, DB={DB_NAME}, User={DB_USER}")

# Inicializar o banco de dados
db = SQLAlchemy(app)

# ============================================
# MODELS (definir antes de init_telemetry)
# ============================================
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'created_at': self.created_at.isoformat()
        }

class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.Text, nullable=False)
    ip_address = db.Column(db.String(50))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def to_dict(self):
        return {
            'id': self.id,
            'message': self.message,
            'ip_address': self.ip_address,
            'created_at': self.created_at.isoformat()
        }

class RequestLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    method = db.Column(db.String(10), nullable=False)
    endpoint = db.Column(db.String(200), nullable=False)
    ip_address = db.Column(db.String(50))
    status_code = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def to_dict(self):
        return {
            'id': self.id,
            'method': self.method,
            'endpoint': self.endpoint,
            'ip_address': self.ip_address,
            'status_code': self.status_code,
            'created_at': self.created_at.isoformat()
        }

# ============================================
# INICIALIZAR TELEMETRY DENTRO DO CONTEXTO
# ============================================
from otel_config import init_telemetry

# CRITICAL FIX: Inicializar dentro do app context
with app.app_context():
    tracer, meter = init_telemetry(app, db.engine)
    
    # Criar tabelas
    try:
        db.create_all()
        logger.info("Database tables created successfully")
    except Exception as e:
        logger.error(f"Error creating database tables: {e}")

# Criar métricas customizadas (fora do context é ok)
request_counter = meter.create_counter(
    name="http_requests_total",
    description="Total de requisições HTTP",
    unit="1"
)

message_counter = meter.create_counter(
    name="messages_created_total",
    description="Total de mensagens criadas",
    unit="1"
)

user_counter = meter.create_counter(
    name="users_created_total",
    description="Total de usuários criados",
    unit="1"
)

# ============================================
# ROUTES
# ============================================

@app.route('/')
def hello():
    logger.info("Hello endpoint accessed")
    return "Hello, World!"

@app.route('/user/<name>')
def get_user(name):
    with tracer.start_as_current_span("get_user_operation") as span:
        span.set_attribute("user.name", name)
        span.set_attribute("user.name.length", len(name))
        
        logger.info(f"User endpoint accessed for: {name}")
        
        try:
            if len(name) < 2:
                span.set_status(Status(StatusCode.ERROR, "Name too short"))
                raise ValueError("Name too short")
            
            with tracer.start_as_current_span("database.check_user"):
                user = User.query.filter_by(name=name).first()
            
            if not user:
                with tracer.start_as_current_span("database.create_user"):
                    user = User(name=name)
                    db.session.add(user)
                    db.session.commit()
                    logger.info(f"New user created: {name}")
                    
                    user_counter.add(1, {"operation": "create"})
                    span.add_event("user_created", {"user_id": user.id})
            
            span.set_attribute("user.id", user.id)
            span.set_status(Status(StatusCode.OK))
            
            return jsonify({
                "message": f"Hello, {name}!",
                "user": user.to_dict()
            })
            
        except ValueError as e:
            logger.error(f"Validation error in get_user: {e}")
            return jsonify({"error": "Name must be at least 2 characters"}), 400
        except Exception as e:
            span.set_status(Status(StatusCode.ERROR, str(e)))
            span.record_exception(e)
            logger.error(f"Database error in get_user: {e}")
            return jsonify({"error": "Internal server error"}), 500

@app.route('/submit', methods=['POST'])
def submit_data():
    with tracer.start_as_current_span("submit_data_operation") as span:
        logger.info("Submit endpoint accessed")
        
        try:
            data = request.get_json()
            
            if not data:
                span.set_status(Status(StatusCode.ERROR, "No JSON data"))
                return jsonify({"status": "error", "message": "No JSON data received"}), 400
            
            if 'message' not in data:
                span.set_status(Status(StatusCode.ERROR, "Missing message field"))
                return jsonify({"status": "error", "message": "Missing 'message' field"}), 400
            
            span.set_attribute("message.length", len(data['message']))
            span.set_attribute("request.ip", request.remote_addr)
            
            with tracer.start_as_current_span("database.insert_message"):
                message_entry = Message(
                    message=data['message'],
                    ip_address=request.remote_addr
                )
                db.session.add(message_entry)
                db.session.commit()
                
                span.set_attribute("message.id", message_entry.id)
            
            message_counter.add(1, {"source": "api"})
            
            span.add_event("message_saved", {
                "message_id": message_entry.id,
                "timestamp": datetime.now().isoformat()
            })
            
            span.set_status(Status(StatusCode.OK))
            
            logger.info(f"Successfully processed and saved message: {data['message']}")
            return jsonify({
                "status": "success",
                "received_message": data['message'],
                "message_id": message_entry.id,
                "response": "Data received and saved successfully!",
                "timestamp": datetime.now().isoformat()
            })
            
        except Exception as e:
            span.set_status(Status(StatusCode.ERROR, str(e)))
            span.record_exception(e)
            logger.error(f"Unexpected error in submit_data: {e}")
            db.session.rollback()
            return jsonify({"status": "error", "message": "Internal server error"}), 500

@app.before_request
def before_request_telemetry():
    request_counter.add(1, {
        "method": request.method,
        "endpoint": request.endpoint or "unknown"
    })

@app.route('/health')
def health_check():
    logger.info("Health check accessed")
    try:
        db.session.execute(text('SELECT 1'))
        db_status = "connected"
        user_count = User.query.count()
        message_count = Message.query.count()
        log_count = RequestLog.query.count()
    except Exception as e:
        db_status = f"error: {str(e)}"
        user_count = message_count = log_count = 0
    
    return jsonify({
        "status": "healthy",
        "database": db_status,
        "database_stats": {
            "users": user_count,
            "messages": message_count,
            "request_logs": log_count
        },
        "timestamp": datetime.now().isoformat(),
        "version": "1.0.0"
    })

if __name__ == '__main__':
    host = os.getenv('FLASK_HOST', '0.0.0.0')
    port = int(os.getenv('FLASK_PORT', '5000'))
    
    logger.info(f"Starting Flask application on {host}:{port}...")
    app.run(debug=False, host=host, port=port)