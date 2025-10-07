from opentelemetry import trace, metrics
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource, SERVICE_NAME, SERVICE_VERSION
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.instrumentation.flask import FlaskInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
import os
import logging

logger = logging.getLogger(__name__)

def init_telemetry(app, db_engine):
    """
    Inicializa toda a instrumentação OpenTelemetry
    """
    
    # Passo 2.1: Criar o Resource (identifica seu serviço)
    resource = Resource.create({
        SERVICE_NAME: os.getenv("OTEL_SERVICE_NAME", "flask-app"),
        SERVICE_VERSION: "1.0.0",
        "environment": os.getenv("ENVIRONMENT", "development"),
        "team": "platform-team"
    })
    
    # Passo 2.2: Configurar Traces
    trace_provider = TracerProvider(resource=resource)
    
    # Configurar o exporter para traces
    otlp_trace_exporter = OTLPSpanExporter(
        endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317"),
        insecure=True  # Use False em produção com TLS
    )
    
    # Adicionar o processor
    trace_provider.add_span_processor(
        BatchSpanProcessor(otlp_trace_exporter)
    )
    
    # Registrar o provider globalmente
    trace.set_tracer_provider(trace_provider)
    
    # Passo 2.3: Configurar Metrics
    metric_reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(
            endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317"),
            insecure=True
        ),
        export_interval_millis=60000  # Exporta a cada 60 segundos
    )
    
    metric_provider = MeterProvider(
        resource=resource,
        metric_readers=[metric_reader]
    )
    
    metrics.set_meter_provider(metric_provider)
    
    # Passo 2.4: Instrumentação automática
    FlaskInstrumentor().instrument_app(app)
    SQLAlchemyInstrumentor().instrument(engine=db_engine)
    
    logger.info("OpenTelemetry instrumentation initialized successfully")
    
    return trace.get_tracer(__name__), metrics.get_meter(__name__)