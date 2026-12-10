"""Login obrigatório, credenciais com hash e bloqueio persistido no banco."""
import os
import secrets
import re
from sqlalchemy.exc import IntegrityError
from datetime import datetime, timedelta
from urllib.parse import urlsplit, urlencode, parse_qsl
from flask import request, session, redirect, url_for, render_template, jsonify, abort, g, flash
from werkzeug.security import generate_password_hash, check_password_hash
from models import db, Usuario

ACESSOS_LOJA = (('motoshow.parauapebas','Parauapebas'),('motoshow.maraba','MOTOSHOW MARABA'),('motoshow.imperatriz','MOTOSHOW IMPERATRIZ'),('motoshow.balsas','MOTOSHOW BALSAS'),('motoshow.palmas','MOTOSHOW PALMAS'),('motoshow.belem','MOTOSHOW BELEM'),('motoshow.castanhal','MOTOSHOW CASTANHAL'),('motoshow.tailandia','MOTOSHOW TAILANDIA'),('motoshow.ananindeua','MOTOSHOW ANANINDEUA'),('motoshow.ceilandia','MOTOSHOW CEILANDIA'),('motoshow.unai','MOTOSHOW UNAI'),('motoshow.jardim.botanico','MOTOSHOW JARDIM BOTANICO'),('motoshow.formosa','MOTOSHOW FORMOSA'),('motoshow.luziania','MOTOSHOW LUZIANIA'),('motoshow.barreiras','MOTOSHOW BARREIRAS'))


def configure_auth(app):
    with app.app_context():
        name=os.environ.get('ADMIN_USERNAME','admin').strip().lower()
        password=os.environ.get('ADMIN_PASSWORD')
        if password and not db.session.scalar(db.select(Usuario.id)):
            if len(password)<12:
                raise RuntimeError('A senha inicial deve ter pelo menos 12 caracteres.')
            db.session.add(Usuario(login=name,senha_hash=generate_password_hash(password)))
            db.session.commit()
        from inventario_models import UnidadeEstoque
        password_hash=os.environ.get('LOJAS_SENHA_HASH','')
        for login,nome_unidade in ACESSOS_LOJA:
            unit=db.session.scalar(db.select(UnidadeEstoque).where(UnidadeEstoque.nome==nome_unidade,UnidadeEstoque.ativo.is_(True)))
            user=db.session.scalar(db.select(Usuario).where(Usuario.login==login))
            if password_hash and unit and not user:
                db.session.add(Usuario(login=login,nome=nome_unidade,perfil='LOJA',unidade_id=unit.id,senha_hash=password_hash))
            elif user and user.id!=1:
                user.nome=nome_unidade;user.perfil='LOJA';user.unidade_id=unit.id;user.versao+=1
        db.session.commit()

    @app.before_request
    def require_login():
        session.setdefault('csrf',secrets.token_hex(24))
        g.usuario=db.session.get(Usuario,session.get('usuario_id')) if session.get('usuario_id') else None
        if g.usuario and (not g.usuario.ativo or session.get('usuario_versao')!=g.usuario.versao):
            g.usuario=None
            session.clear()
        if request.endpoint in ['login','selecionar_unidade','static','healthz']:
            return
        if not g.usuario:
            if request.path.startswith('/api/') or request.endpoint=='inventario.api_localizar':
                return jsonify(error='Faça login para acessar o sistema.'),401
            if request.method!='GET':
                abort(400,description='Faça login e recarregue o formulário.')
            return redirect(url_for('login',next=request.full_path))
        if g.usuario.consulta_oficina:
            read_paths={'/','/api/dashboard','/ordens','/passagens','/garantia','/seguro','/faturamento','/faturamento/lancamentos','/pedidos','/relatorios','/patio/oficina','/minha-senha','/logout'}
            own=request.path in ('/minha-senha','/logout')
            if request.method not in ('GET','HEAD') and not own:
                abort(403,description='Acesso somente para consulta e download de relatorios.')
            if request.path not in read_paths and not re.fullmatch(r'/patio/motos/\d+',request.path):
                abort(403,description='Acesso restrito a consulta da oficina e faturamento.')
        from estoque_acesso import autorizar_requisicao
        denied=autorizar_requisicao()
        if denied is not None:return denied
        if request.endpoint in ['cadastrar_usuario','atualizar_usuario','backup','restaurar','importacao_inicial','backup_relatorios'] and not g.usuario.administrador:
            abort(403)

    @app.before_request
    def aplicar_unidade_da_sessao():
        """Abre as telas analiticas na cidade escolhida apos o login."""
        endpoints={'dashboard','dashboard_data','listagem','mensal.painel','pedidos.listagem',
            'gerencial.painel','central.painel','central.api','central.relatorio','patio.listagem'}
        if not g.usuario or request.method not in ('GET','HEAD') or request.endpoint not in endpoints:
            return
        unit=session.get('unidade_atual')
        if not unit:
            return
        params=parse_qsl(request.query_string.decode('utf-8'),keep_blank_values=True)
        if g.usuario.loja_exclusiva:
            if any(key=='unidade' and value==unit for key,value in params):
                return
            params=[(key,value) for key,value in params if key!='unidade']
        elif any(key=='unidade' for key,_ in params):
            return
        return redirect(request.path+'?'+urlencode(params+[('unidade',unit)]))

    @app.context_processor
    def usuarios_context():
        if request.endpoint=='configuracoes' and g.usuario and g.usuario.administrador:
            from inventario_models import UnidadeEstoque
            from estoque_acesso import PERFIS
            units=db.session.scalars(db.select(UnidadeEstoque).where(UnidadeEstoque.ativo.is_(True)).order_by(UnidadeEstoque.nome)).all()
            return {'usuarios_cadastrados':db.session.scalars(db.select(Usuario).order_by(Usuario.login)).all(),'perfis_usuarios':PERFIS,'unidades_usuarios':units,'nomes_unidades_usuarios':{u.id:u.nome for u in units}}
        return {}

    @app.post('/configuracoes/usuarios')
    def cadastrar_usuario():
        name=request.form.get('usuario','').strip().lower()
        password=request.form.get('senha','')
        from estoque_acesso import PERFIS
        from inventario_models import UnidadeEstoque, PapelEstoque
        role=request.form.get('perfil','OPERADOR')
        unit=db.session.get(UnidadeEstoque,request.form.get('unidade_id',type=int)) if request.form.get('unidade_id') else None
        display=request.form.get('nome','').strip()
        if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{2,79}',name):
            flash('Use um usuário de 3 a 80 caracteres: letras sem acento, números, ponto, hífen ou sublinhado.','danger')
        elif role not in PERFIS or len(display)>160 or (request.form.get('unidade_id') and (not unit or not unit.ativo)) or (role=='ESTOQUE_MOTOS' and not unit):
            flash('Selecione um perfil válido e uma unidade ativa para ESTOQUE_MOTOS. Nome: até 160 caracteres.','danger')
        elif not 12<=len(password)<=128:
            flash('A senha deve ter entre 12 e 128 caracteres.','danger')
        elif password!=request.form.get('confirmar',''):
            flash('A confirmação da senha não confere.','danger')
        else:
            try:
                user=Usuario(login=name,nome=display,perfil=role,unidade_id=unit.id if unit else None,ativo=request.form.get('ativo','sim')=='sim',senha_hash=generate_password_hash(password))
                db.session.add(user);db.session.flush()
                db.session.add(PapelEstoque(usuario_id=user.id,papel='CONSULTA' if role=='CONSULTA_OFICINA' else 'OPERADOR' if role=='ESTOQUE_MOTOS' else role))
                from inventario_service import auditar
                auditar(None,'CRIAÇÃO DE USUÁRIO',novo=dict(usuario_id=user.id,login=name,perfil=role,unidade_id=user.unidade_id,ativo=user.ativo))
                db.session.commit()
                flash('Usuário cadastrado. Ele já pode entrar no sistema e alterar sua própria senha.','success')
            except IntegrityError:
                db.session.rollback()
                flash('Este usuário já está cadastrado. Escolha outro nome.','danger')
        return redirect(url_for('configuracoes')+'#usuarios')

    @app.post('/configuracoes/usuarios/<int:ident>')
    def atualizar_usuario(ident):
        from estoque_acesso import PERFIS
        from inventario_models import UnidadeEstoque, PapelEstoque
        from inventario_service import auditar
        user=db.get_or_404(Usuario,ident)
        role=request.form.get('perfil')
        unit=db.session.get(UnidadeEstoque,request.form.get('unidade_id',type=int)) if request.form.get('unidade_id') else None
        active=request.form.get('ativo')=='sim'
        display=request.form.get('nome','').strip()
        if ident==1 or ident==g.usuario.id or role not in PERFIS or len(display)>160 or (request.form.get('unidade_id') and (not unit or not unit.ativo)) or (role=='ESTOQUE_MOTOS' and not unit):
            abort(400,description='Perfil/unidade inválidos ou conta protegida. A conta principal e o próprio acesso são preservados.')
        before=dict(perfil=user.perfil,unidade_id=user.unidade_id,ativo=user.ativo,nome=user.nome)
        user.nome=display;user.perfil=role;user.unidade_id=unit.id if unit else None;user.ativo=active;user.versao+=1
        p=db.session.get(PapelEstoque,ident)
        if not p:p=PapelEstoque(usuario_id=ident);db.session.add(p)
        p.papel='CONSULTA' if role=='CONSULTA_OFICINA' else 'OPERADOR' if role=='ESTOQUE_MOTOS' else role
        auditar(None,'ALTERAÇÃO DE ACESSO',before,novo=dict(usuario_id=ident,perfil=role,unidade_id=user.unidade_id,ativo=active,nome=display))
        db.session.commit()
        flash('Acesso atualizado. As sessões anteriores deste usuário foram encerradas.','success')
        return redirect(url_for('configuracoes')+'#usuarios')

    @app.after_request
    def security_headers(response):
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['X-Frame-Options']='SAMEORIGIN'
        response.headers['Referrer-Policy']='same-origin'
        if request.endpoint!='static':
            response.headers['Cache-Control']='no-store'
        if app.config['SESSION_COOKIE_SECURE']:
            response.headers['Strict-Transport-Security']='max-age=31536000'
        return response

    @app.route('/login',methods=['GET','POST'])
    def login():
        error=None
        if request.method=='POST':
            name=request.form.get('usuario','').strip().lower()
            user=db.session.scalar(db.select(Usuario).where(Usuario.login==name).with_for_update())
            now=datetime.utcnow()
            blocked=user and user.bloqueado_ate and user.bloqueado_ate>now
            valid=check_password_hash(user.senha_hash if user else app.config['DUMMY_PASSWORD_HASH'],request.form.get('senha',''))
            if user and user.ativo and valid and not blocked:
                user.tentativas=0; user.bloqueado_ate=None; db.session.commit()
                session.clear(); session.permanent=True
                target=request.args.get('next','/')
                parsed=urlsplit(target)
                if parsed.scheme or parsed.netloc or not target.startswith('/') or target.startswith('//') or '\\' in target:
                    target='/'
                session.update(selecionar_usuario_id=user.id,selecionar_usuario_versao=user.versao,
                    login_destino='/patio' if user.estoque_exclusivo else target,csrf=secrets.token_hex(24))
                if user.estoque_exclusivo or user.loja_exclusiva:
                    from inventario_models import UnidadeEstoque
                    unit=db.session.get(UnidadeEstoque,user.unidade_id)
                    if not unit or not unit.ativo:
                        session.clear(); error='Este acesso nao possui uma unidade ativa vinculada.'
                    else:
                        session.update(usuario_id=user.id,usuario_versao=user.versao,unidade_atual=unit.nome)
                        session.pop('selecionar_usuario_id',None);session.pop('selecionar_usuario_versao',None)
                        return redirect('/patio' if user.estoque_exclusivo else target)
                else:
                    return redirect(url_for('selecionar_unidade'))
            if user and not blocked:
                user.tentativas+=1
                if user.tentativas>=5:
                    user.bloqueado_ate=now+timedelta(minutes=15); user.tentativas=0
                db.session.commit()
            error='Usuário ou senha inválidos. Após várias tentativas, aguarde 15 minutos.'
        return render_template('login.html',error=error),401 if error else 200

    @app.route('/selecionar-unidade',methods=['GET','POST'])
    def selecionar_unidade():
        from inventario_models import UnidadeEstoque
        autenticado=bool(g.usuario)
        user=g.usuario if autenticado else db.session.get(Usuario,session.get('selecionar_usuario_id'))
        versao=user.versao if autenticado and user else session.get('selecionar_usuario_versao')
        if not user or not user.ativo or user.versao!=versao:
            session.clear()
            return redirect(url_for('login'))
        units=db.session.scalars(db.select(UnidadeEstoque).where(UnidadeEstoque.ativo.is_(True)).order_by(UnidadeEstoque.nome)).all()
        if request.method=='POST':
            unit=db.session.get(UnidadeEstoque,request.form.get('unidade_id',type=int))
            if not unit or not unit.ativo:
                return render_template('selecionar_unidade.html',unidades=units,error='Selecione uma cidade valida.'),400
            target='/' if autenticado else session.get('login_destino','/')
            session.clear();session.permanent=True
            session.update(usuario_id=user.id,usuario_versao=user.versao,unidade_atual=unit.nome,csrf=secrets.token_hex(24))
            parsed=urlsplit(target)
            if parsed.scheme or parsed.netloc or not target.startswith('/') or target.startswith('//') or '\\' in target:
                target='/'
            separator='&' if '?' in target else '?'
            return redirect(target+separator+urlencode({'unidade':unit.nome}))
        return render_template('selecionar_unidade.html',unidades=units,error=None)


    app.config['DUMMY_PASSWORD_HASH']=generate_password_hash(secrets.token_urlsafe(24))

    @app.post('/logout')
    def logout():
        session.clear()
        return redirect(url_for('login'))

    @app.route('/minha-senha',methods=['GET','POST'])
    def minha_senha():
        if request.method=='POST':
            password=request.form.get('nova','')
            if not check_password_hash(g.usuario.senha_hash,request.form.get('atual','')):
                flash('Senha atual inválida.','danger')
            elif len(password)<12 or password!=request.form.get('confirmar'):
                flash('Use pelo menos 12 caracteres e repita a nova senha.','danger')
            else:
                g.usuario.senha_hash=generate_password_hash(password); g.usuario.versao+=1
                db.session.commit(); session.clear()
                return redirect(url_for('login'))
        return render_template('senha.html',page='configuracoes')
