"""Entidades independentes do inventário manual de peças."""
from datetime import datetime
from models import db

def agora(): return datetime.now()

class LocalizacaoPeca(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    codigo=db.Column(db.String(40),nullable=False,unique=True,index=True)
    rua=db.Column(db.String(20),nullable=False,default='')
    prateleira=db.Column(db.String(20),nullable=False,default='')
    nivel=db.Column(db.String(20),nullable=False,default='')
    posicao=db.Column(db.String(20),nullable=False,default='')
    ativo=db.Column(db.Boolean,nullable=False,default=True)

class PecaMestre(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    codigo=db.Column(db.String(80),nullable=False,unique=True,index=True)
    codigo_barras=db.Column(db.String(120),unique=True)
    descricao=db.Column(db.String(255),nullable=False)
    categoria=db.Column(db.String(100),default='')
    marca=db.Column(db.String(100),default='')
    unidade_medida=db.Column(db.String(20),nullable=False,default='UN')
    saldo_referencia=db.Column(db.Integer,nullable=False,default=0)
    ativo=db.Column(db.Boolean,nullable=False,default=True)
    etiqueta_foto=db.Column(db.LargeBinary)
    etiqueta_tipo=db.Column(db.String(100),default='')
    observacao=db.Column(db.Text,default='')
    criado_em=db.Column(db.DateTime,nullable=False,default=agora)
    criado_por=db.Column(db.String(100),nullable=False,default='')
    atualizado_em=db.Column(db.DateTime,nullable=False,default=agora,onupdate=agora)

class InventarioPecas(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    codigo=db.Column(db.String(40),nullable=False,unique=True)
    nome=db.Column(db.String(200),nullable=False)
    status=db.Column(db.String(30),nullable=False,default='EM_CONFERENCIA')
    aberto_em=db.Column(db.DateTime,nullable=False,default=agora)
    aberto_por=db.Column(db.String(100),nullable=False)
    encerrado_em=db.Column(db.DateTime)
    encerrado_por=db.Column(db.String(100))
    observacao=db.Column(db.Text,default='')

class ContagemPeca(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    inventario_id=db.Column(db.Integer,db.ForeignKey('inventario_pecas.id'),nullable=False,index=True)
    peca_id=db.Column(db.Integer,db.ForeignKey('peca_mestre.id'),index=True)
    localizacao_id=db.Column(db.Integer,db.ForeignKey('localizacao_peca.id'),nullable=False)
    quantidade=db.Column(db.Integer,nullable=False)
    evidencia=db.Column(db.LargeBinary)
    evidencia_tipo=db.Column(db.String(100),default='')
    conferido_em=db.Column(db.DateTime,nullable=False,default=agora)
    conferido_por=db.Column(db.String(100),nullable=False)
    observacao=db.Column(db.Text,default='')
    peca=db.relationship('PecaMestre')
    localizacao=db.relationship('LocalizacaoPeca')
    __table_args__=(db.UniqueConstraint('inventario_id','peca_id','localizacao_id'),)

class LeituraInventarioPeca(db.Model):
    """Leitura simples: referencia, quantidade e foto, sem cadastro mestre."""
    id=db.Column(db.Integer,primary_key=True)
    inventario_id=db.Column(db.Integer,db.ForeignKey('inventario_pecas.id'),nullable=False,index=True)
    referencia=db.Column(db.String(120),nullable=False,index=True)
    quantidade=db.Column(db.Integer,nullable=False)
    evidencia=db.Column(db.LargeBinary,nullable=False)
    evidencia_tipo=db.Column(db.String(100),nullable=False)
    conferido_em=db.Column(db.DateTime,nullable=False,default=agora)
    conferido_por=db.Column(db.String(100),nullable=False)

class AuditoriaPecas(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    inventario_id=db.Column(db.Integer,db.ForeignKey('inventario_pecas.id'),index=True)
    peca_id=db.Column(db.Integer,db.ForeignKey('peca_mestre.id'),index=True)
    acao=db.Column(db.String(80),nullable=False)
    usuario=db.Column(db.String(100),nullable=False)
    criado_em=db.Column(db.DateTime,nullable=False,default=agora)
    anterior=db.Column(db.JSON,default=dict)
    novo=db.Column(db.JSON,default=dict)
    observacao=db.Column(db.Text,default='')

class DivergenciaPeca(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    inventario_id=db.Column(db.Integer,db.ForeignKey('inventario_pecas.id'),nullable=False,index=True)
    peca_id=db.Column(db.Integer,db.ForeignKey('peca_mestre.id'),nullable=False,index=True)
    saldo_referencia=db.Column(db.Integer,nullable=False)
    saldo_fisico=db.Column(db.Integer,nullable=False)
    status=db.Column(db.String(30),nullable=False,default='AGUARDANDO_ANALISE')
    justificativa=db.Column(db.Text,default='')
    decidido_por=db.Column(db.String(100),default='')
    decidido_em=db.Column(db.DateTime)
    peca=db.relationship('PecaMestre')
    __table_args__=(db.UniqueConstraint('inventario_id','peca_id'),)

class PermissaoPecas(db.Model):
    usuario_id=db.Column(db.Integer,db.ForeignKey('usuario.id'),primary_key=True)
    acao=db.Column(db.String(40),primary_key=True)
    permitido=db.Column(db.Boolean,nullable=False,default=True)

