import io
import uuid
from types import SimpleNamespace
from unittest.mock import Mock
from flask import Flask, g, session, render_template_string, request, abort
from werkzeug.datastructures import FileStorage
import pytest
import crm_revisoes as crm


def arquivo(texto, nome='lista.csv'):
    return FileStorage(stream=io.BytesIO(texto.encode('utf-8')), filename=nome)


def test_importar_cabecalhos_legado():
    contatos, ignorados = crm.importar_contatos(arquivo(
        'NOME DO CLIENTE;CELULAR DO CLIENTE;MODELO;TIPO DA PROXIMA REVISAO;STATUS_ENVIO\n'
        'Cliente Teste;94999990001;FAZER 250;1.000 km;PENDENTE\n'
        'Cliente Enviado;94999990002;FAZER 250;1.000 km;ENVIADO\n'))
    assert len(contatos)==1 and ignorados==1
    assert contatos[0]['telefone']=='94999990001'


def test_importacao_invalida():
    with pytest.raises(ValueError):
        crm.importar_contatos(arquivo('NOME;MODELO\nTeste;FZ25'))
    with pytest.raises(ValueError):
        crm.importar_contatos(arquivo('NOME;TELEFONE;MODELO;PERIODO_REVISAO\nTeste;;FZ25;1000'))


@pytest.fixture
def app():
    app = Flask(__name__)
    app.secret_key = 'teste'
    app.config['TESTING'] = True
    @app.before_request
    def auth():
        g.usuario = SimpleNamespace(administrador=request.headers.get('Admin')=='sim',login='admin')
        if request.method=='POST' and request.form.get('csrf')!='teste':
            abort(400)
    app.register_blueprint(crm.bp)
    return app


def test_permissao_csrf_e_autorizacao(app, monkeypatch):
    api = Mock(return_value={'id':str(uuid.uuid4())})
    monkeypatch.setattr(crm,'bot_api',api)
    client=app.test_client()
    assert client.get('/crm-revisoes/').status_code==403
    assert client.post('/crm-revisoes/campanhas',headers={'Admin':'sim'}).status_code==400
    r=client.post('/crm-revisoes/campanhas',data={'csrf':'teste','nome':'Piloto','unidade':'Parauapebas','ident':str(uuid.uuid4())},headers={'Admin':'sim'})
    assert r.status_code==302
    api.assert_not_called()


def test_cria_somente_rascunho(app, monkeypatch):
    ident=str(uuid.uuid4())
    api=Mock(return_value={'id':ident})
    monkeypatch.setattr(crm,'bot_api',api)
    c=app.test_client()
    r=c.post('/crm-revisoes/campanhas',data={'csrf':'teste','nome':'Piloto','unidade':'Parauapebas','ident':ident,'autorizado':'sim',
          'arquivo':(io.BytesIO(b'NOME;TELEFONE;MODELO;PERIODO_REVISAO\nTeste;94999990001;FZ25;1000'),'lista.csv')},headers={'Admin':'sim'})
    assert r.status_code==302
    assert api.call_count==1
    assert api.call_args.args[0]=='/campanhas'
    assert api.call_args.args[2]['operador']=='admin'
    assert 'acao' not in api.call_args.args[2]


def test_menu_e_telas_no_app_real(tmp_path, monkeypatch):
    import app as modulo
    from models import db, Usuario
    from werkzeug.security import generate_password_hash
    monkeypatch.setattr(modulo,'ROOT',tmp_path)
    app=modulo.create_app('sqlite:///'+str(tmp_path/'crm-ui.db'))
    app.config['TESTING']=True
    ident=str(uuid.uuid4())
    campanha=dict(id=ident,nome='Piloto fictício',unidade='Parauapebas',operador='admin',
        status='RASCUNHO',criado_em='2026-12-14T09:00:00',total=1,enviados=0,respondidos=0,
        agendados=0,realizados=0,followups=0,estados={'PENDENTE':1},
        contatos=[dict(nome='Cliente teste',telefone='5594999990001',modelo='FAZER',periodo='1000 km',
            status='PENDENTE',motivo='',enviado_em=None,retorno=None,resposta_em=None,
            followup='PENDENTE',followup_em=None,protocolo=None)])
    def fake(path,*args):
        if path.startswith('/campanhas/'):
            return {'campanha':campanha,'disparos_liberados':False}
        return {'campanhas':[campanha],'unidades':['Parauapebas'],'disparos_liberados':False}
    monkeypatch.setattr(crm,'bot_api',fake)
    with app.app_context():
        admin=Usuario(login='admin-crm',perfil='ADMIN',senha_hash=generate_password_hash('teste-12345678'))
        operador=Usuario(login='operador-crm',perfil='OPERADOR',senha_hash=generate_password_hash('teste-12345678'))
        db.session.add_all([admin,operador]);db.session.commit();uid=admin.id;op=operador.id
    cli=app.test_client()
    with cli.session_transaction() as s:s.update(usuario_id=uid,usuario_versao=1,unidade_atual='Parauapebas')
    r=cli.get('/crm-revisoes/')
    assert r.status_code==200 and 'Piloto fictício' in r.get_data(as_text=True)
    r=cli.get('/crm-revisoes/campanhas/'+ident)
    assert r.status_code==200 and 'Cliente teste' in r.get_data(as_text=True)
    r=cli.get('/',follow_redirects=True)
    assert r.status_code==200 and 'Acessar CRM' in r.get_data(as_text=True)
    with cli.session_transaction() as s:s.update(usuario_id=op,usuario_versao=1)
    assert cli.get('/crm-revisoes/').status_code==403
    with app.app_context():db.session.remove();db.engine.dispose()
