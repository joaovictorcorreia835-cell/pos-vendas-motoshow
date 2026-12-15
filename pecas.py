"""Cadastro e inventário físico manual de peças, sem integração externa."""
import io
import logging
from datetime import datetime
from flask import Blueprint, abort, flash, g, redirect, render_template, request, send_file, url_for, jsonify
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from models import db, Usuario
from pecas_models import PecaMestre, LocalizacaoPeca, InventarioPecas, ContagemPeca, LeituraInventarioPeca, AuditoriaPecas, DivergenciaPeca, PermissaoPecas

bp=Blueprint('pecas_inventario',__name__,url_prefix='/estoque-pecas')
logger=logging.getLogger(__name__)
def pode(nivel='LEITURA'):
    if not getattr(g,'usuario',None): abort(403)
    if g.usuario.administrador: return
    perfil=g.usuario.perfil
    permitted={'LEITURA':{'ESTOQUE_PECAS','ESTOQUE_PECAS_OPERADOR','ESTOQUE_PECAS_GESTOR'},'OPERADOR':{'ESTOQUE_PECAS_OPERADOR','ESTOQUE_PECAS_GESTOR'},'GESTOR':{'ESTOQUE_PECAS_GESTOR'}}
    if perfil not in permitted[nivel]: abort(403)
    denied=db.session.get(PermissaoPecas,{'usuario_id':g.usuario.id,'acao':nivel})
    if denied and not denied.permitido: abort(403)
def audit(acao,peca=None,inv=None,anterior=None,novo=None,obs=''):
    db.session.add(AuditoriaPecas(acao=acao,peca_id=peca.id if peca else None,inventario_id=inv.id if inv else None,usuario=g.usuario.login,anterior=anterior or {},novo=novo or {},observacao=obs))
def active(): return db.session.scalar(select(InventarioPecas).where(InventarioPecas.status.in_(['EM_CONFERENCIA','AGUARDANDO_VALIDACAO'])).order_by(InventarioPecas.id.desc()))
def peca_por_referencia(referencia):
    """Mantem a referencia lida e a foto de origem sem exigir descricao."""
    referencia=referencia.strip().upper()
    if not referencia: return None
    part=db.session.scalar(select(PecaMestre).where(db.or_(PecaMestre.codigo==referencia,PecaMestre.codigo_barras==referencia)))
    if part: return part
    part=PecaMestre(codigo=('FOTO-'+referencia)[:80],codigo_barras=referencia[:120],descricao='',saldo_referencia=0,observacao='Origem: leitura de foto confirmada no inventario; descricao nao informada.',criado_por=g.usuario.login)
    db.session.add(part);db.session.flush()
    audit('REFERENCIA REGISTRADA POR FOTO',part,novo={'referencia':referencia,'origem':'foto confirmada pelo usuario'})
    return part
def image(upload):
    if not upload or not upload.filename:return None,None
    declared=upload.mimetype
    raw=upload.read(5*1024*1024+1)
    detected=('image/jpeg' if raw.startswith(b'\xff\xd8\xff') else
              'image/png' if raw.startswith(b'\x89PNG\r\n\x1a\n') else
              'image/webp' if len(raw)>=12 and raw[:4]==b'RIFF' and raw[8:12]==b'WEBP' else None)
    if not raw:
        logger.warning('Upload de imagem rejeitado: arquivo vazio')
        raise ValueError('A imagem não pode estar vazia.')
    if len(raw)>5*1024*1024:
        logger.warning('Upload de imagem rejeitado: tamanho acima do limite')
        raise ValueError('A imagem deve ter até 5 MB.')
    if detected is None:
        logger.warning('Upload de imagem rejeitado: assinatura não reconhecida')
        raise ValueError('Use uma imagem JPEG, PNG ou WEBP válida.')
    if declared!=detected:
        logger.warning('Upload de imagem rejeitado: MIME incompatível com assinatura')
        raise ValueError('O tipo declarado não corresponde ao conteúdo da imagem.')
    return raw,detected

def extrair_cadastro_pdf(upload):
    """Extrai apenas campos mestre; nunca importa saldo, localizacao ou contagem."""
    import re
    import pymupdf
    rows=[]
    document=pymupdf.open(stream=upload.read(),filetype='pdf')
    try:
        for page in document:
            lines={}
            for x,y,_,_,text,*_ in page.get_text('words'):
                lines.setdefault(round(y,1),[]).append((x,text))
            for line in lines.values():
                line.sort()
                code=next((text for x,text in line if x<60 and re.fullmatch(r'\d{1,8}',text)),None)
                reference=' '.join(text for x,text in line if 60<=x<130).strip()
                description=' '.join(text for x,text in line if 130<=x<278).strip()
                if code and re.fullmatch(r'[A-Z0-9]{8,}',reference) and description:
                    rows.append((code,reference,description))
    finally: document.close()
    return rows
@bp.get('/')
def painel():
    pode(); inv=active(); total=db.session.scalar(select(func.count()).select_from(PecaMestre).where(PecaMestre.ativo.is_(True))) or 0
    counted=db.session.scalar(select(func.count(func.distinct(ContagemPeca.peca_id))).where(ContagemPeca.inventario_id==inv.id)) if inv else 0
    reference=db.session.scalar(select(func.coalesce(func.sum(PecaMestre.saldo_referencia),0))) or 0
    physical=db.session.scalar(select(func.coalesce(func.sum(ContagemPeca.quantidade),0)).where(ContagemPeca.inventario_id==inv.id)) if inv else 0
    return render_template('pecas_inventario.html',page='estoque-pecas',tab='painel',inv=inv,total=total,counted=counted,reference=reference,physical=physical,rows=[])
@bp.route('/importar-cadastro',methods=['GET','POST'])
def importar_cadastro():
    pode('GESTOR')
    if request.method=='POST':
        files=[item for item in request.files.getlist('arquivos') if item and item.filename]
        if not files: flash('Selecione ao menos um PDF de inventário.','danger');return redirect(url_for('.importar_cadastro'))
        try:
            extracted=[row for file in files for row in extrair_cadastro_pdf(file)]
            unique={code:(reference,description) for code,reference,description in extracted}
            codes=set(db.session.scalars(select(PecaMestre.codigo)).all())
            refs=set(db.session.scalars(select(PecaMestre.codigo_barras).where(PecaMestre.codigo_barras.is_not(None))).all())
            imported=skipped=0; source=', '.join(file.filename[:120] for file in files)
            for code,(reference,description) in unique.items():
                if code in codes or reference in refs: skipped+=1;continue
                part=PecaMestre(codigo=code,codigo_barras=reference,descricao=description[:255],saldo_referencia=0,observacao='Origem: '+source+'; saldo, localização e quantidade não importados.',criado_por=g.usuario.login)
                db.session.add(part);db.session.flush();audit('IMPORTAÇÃO DE CADASTRO DE PEÇA',part,novo={'codigo':code,'referencia':reference,'origem':source});codes.add(code);refs.add(reference);imported+=1
            db.session.commit();flash(f'Importação concluída: {imported} cadastros inseridos; {skipped} duplicados ignorados.','success')
        except Exception:
            db.session.rollback();logger.exception('Falha na importação de cadastro de peças');flash('Não foi possível processar os PDFs. Nenhum cadastro foi importado.','danger')
        return redirect(url_for('.importar_cadastro'))
    return render_template('pecas_importar.html',page='estoque-pecas')
@bp.route('/cadastro',methods=['GET','POST'])
def cadastro():
    pode('OPERADOR')
    if request.method=='POST':
        code=request.form.get('codigo','').strip().upper(); desc=request.form.get('descricao','').strip()
        if not code or not desc: flash('Código e descrição são obrigatórios.','danger')
        else:
            try:
                p=PecaMestre(codigo=code,codigo_barras=request.form.get('codigo_barras','').strip() or None,descricao=desc,categoria=request.form.get('categoria','').strip(),marca=request.form.get('marca','').strip(),unidade_medida=request.form.get('unidade_medida','UN').strip()[:20],saldo_referencia=int(request.form.get('saldo_referencia','0')),observacao=request.form.get('observacao','').strip(),criado_por=g.usuario.login)
                if p.saldo_referencia<0: raise ValueError('Saldo de referência não pode ser negativo.')
                p.etiqueta_foto,p.etiqueta_tipo=image(request.files.get('etiqueta'))
                db.session.add(p);db.session.flush();audit('CADASTRO DE PEÇA',p,novo={'codigo':code,'saldo_referencia':p.saldo_referencia});db.session.commit();flash('Peça cadastrada.','success');return redirect(url_for('.cadastro'))
            except (IntegrityError,ValueError): db.session.rollback();flash('Código ou código de barras já cadastrado, ou dados inválidos.','danger')
    rows=db.session.scalars(select(PecaMestre).order_by(PecaMestre.codigo)).all();return render_template('pecas_inventario.html',page='estoque-pecas',tab='cadastro',rows=rows,inv=active())
@bp.route('/cadastro/<int:ident>',methods=['GET','POST'])
def editar(ident):
    pode('OPERADOR');p=db.get_or_404(PecaMestre,ident)
    if request.method=='POST':
        before={'codigo':p.codigo,'descricao':p.descricao,'saldo_referencia':p.saldo_referencia}
        try:
            p.codigo=request.form['codigo'].strip().upper();p.codigo_barras=request.form.get('codigo_barras','').strip() or None;p.descricao=request.form['descricao'].strip();p.categoria=request.form.get('categoria','').strip();p.marca=request.form.get('marca','').strip();p.unidade_medida=request.form.get('unidade_medida','UN').strip()[:20];p.saldo_referencia=int(request.form.get('saldo_referencia','0'));p.observacao=request.form.get('observacao','').strip()
            if not p.codigo or not p.descricao or p.saldo_referencia<0: raise ValueError()
            audit('EDIÇÃO DE PEÇA',p,anterior=before,novo={'codigo':p.codigo,'descricao':p.descricao,'saldo_referencia':p.saldo_referencia});db.session.commit();flash('Cadastro atualizado com auditoria.','success');return redirect(url_for('.cadastro'))
        except (ValueError,IntegrityError):db.session.rollback();flash('Dados inválidos ou código duplicado.','danger')
    return render_template('pecas_editar.html',page='estoque-pecas',peca=p)
@bp.get('/api/localizar')
def localizar_peca():
    pode();q=request.args.get('codigo','').strip()
    p=db.session.scalar(select(PecaMestre).where(db.or_(PecaMestre.codigo==q,PecaMestre.codigo_barras==q)))
    return jsonify(peca=dict(id=p.id,codigo=p.codigo,descricao=p.descricao) if p else None)
@bp.get('/historico')
def historico():
    pode();q=select(AuditoriaPecas)
    if request.args.get('peca',type=int):q=q.where(AuditoriaPecas.peca_id==request.args.get('peca',type=int))
    if request.args.get('inventario',type=int):q=q.where(AuditoriaPecas.inventario_id==request.args.get('inventario',type=int))
    if request.args.get('usuario'):q=q.where(AuditoriaPecas.usuario==request.args['usuario'])
    if request.args.get('inicio'):
        q=q.where(AuditoriaPecas.criado_em>=datetime.fromisoformat(request.args['inicio']))
    if request.args.get('fim'):
        q=q.where(AuditoriaPecas.criado_em<datetime.fromisoformat(request.args['fim']) .replace(hour=23,minute=59,second=59))
    if request.args.get('localizacao',type=int):
        ids=select(ContagemPeca.peca_id).where(ContagemPeca.localizacao_id==request.args.get('localizacao',type=int))
        q=q.where(AuditoriaPecas.peca_id.in_(ids))
    rows=db.session.scalars(q.order_by(AuditoriaPecas.id.desc()).limit(500)).all()
    return render_template('pecas_historico.html',page='estoque-pecas',rows=rows,pecas=db.session.scalars(select(PecaMestre).order_by(PecaMestre.codigo)).all(),inventarios=db.session.scalars(select(InventarioPecas).order_by(InventarioPecas.id.desc())).all(),locais=db.session.scalars(select(LocalizacaoPeca).order_by(LocalizacaoPeca.codigo)).all())
@bp.route('/permissoes',methods=['GET','POST'])
def permissoes():
    pode('GESTOR')
    if request.method=='POST':
        uid=request.form.get('usuario_id',type=int)
        if uid==g.usuario.id: abort(400,description='Não é permitido alterar as próprias permissões.')
        user=db.get_or_404(Usuario,uid)
        for acao in ('LEITURA','OPERADOR','GESTOR'):
            row=db.session.get(PermissaoPecas,{'usuario_id':uid,'acao':acao})
            allowed=request.form.get(acao)=='sim'
            if row is None: db.session.add(PermissaoPecas(usuario_id=uid,acao=acao,permitido=allowed))
            else: row.permitido=allowed
        audit('ALTERAÇÃO DE PERMISSÕES',novo={'usuario_id':uid,'login':user.login},obs='Alteração administrativa de permissões de peças')
        db.session.commit();flash('Permissões atualizadas com auditoria.','success')
    perms={(p.usuario_id,p.acao):p.permitido for p in db.session.scalars(select(PermissaoPecas)).all()}
    return render_template('pecas_permissoes.html',page='estoque-pecas',usuarios=db.session.scalars(select(Usuario).order_by(Usuario.login)).all(),perms=perms)
@bp.get('/relatorios/<int:ident>')
def relatorio(ident):
    pode();inv=db.get_or_404(InventarioPecas,ident);totals={}
    for code,reference,quantity in db.session.execute(select(PecaMestre.codigo,PecaMestre.codigo_barras,func.sum(ContagemPeca.quantidade)).join(ContagemPeca,ContagemPeca.peca_id==PecaMestre.id).where(ContagemPeca.inventario_id==ident).group_by(PecaMestre.id,PecaMestre.codigo,PecaMestre.codigo_barras)):
        key=reference or code;totals[key]=totals.get(key,0)+quantity
    for reference,quantity in db.session.execute(select(LeituraInventarioPeca.referencia,func.sum(LeituraInventarioPeca.quantidade)).where(LeituraInventarioPeca.inventario_id==ident).group_by(LeituraInventarioPeca.referencia)):
        totals[reference]=totals.get(reference,0)+quantity
    data=[[reference,totals[reference]] for reference in sorted(totals)]
    if request.args.get('export')=='xlsx':
        from exportacoes import workbook_response
        return workbook_response('Inventario de pecas',['Referencia','Quantidade'],data,f'inventario_pecas_{inv.codigo}.xlsx',set(),set(),{2})
    if request.args.get('export')=='pdf':
        from reportlab.lib.pagesizes import A4;from reportlab.platypus import SimpleDocTemplate,Table
        stream=io.BytesIO();SimpleDocTemplate(stream,pagesize=A4).build([Table([['Referencia','Quantidade']]+data,repeatRows=1)]);stream.seek(0);return send_file(stream,as_attachment=True,download_name=f'inventario_pecas_{inv.codigo}.pdf',mimetype='application/pdf')
    return jsonify(inventario=inv.codigo,linhas=data)
@bp.get('/relatorios/<int:ident>/divergencias/<status>')
def relatorio_divergencias(ident,status):
    """Relatorios separados de divergencias; leitura nunca altera saldos."""
    pode(); inv=db.get_or_404(InventarioPecas,ident)
    statuses={'aguardando':'AGUARDANDO_ANALISE','aprovadas':'APROVADA','rejeitadas':'REJEITADA'}
    if status not in statuses: abort(404)
    rows=db.session.scalars(select(DivergenciaPeca).where(DivergenciaPeca.inventario_id==inv.id,DivergenciaPeca.status==statuses[status]).order_by(DivergenciaPeca.id)).all()
    data=[[d.peca.codigo,d.peca.descricao,d.saldo_referencia,d.saldo_fisico,d.saldo_fisico-d.saldo_referencia,d.status,d.decidido_por] for d in rows]
    headers=['Codigo','Descricao','Saldo de referencia','Quantidade fisica','Diferenca','Status','Responsavel']
    if request.args.get('export')=='xlsx':
        from exportacoes import workbook_response
        return workbook_response('Divergencias de pecas',headers,data,f'divergencias_pecas_{inv.codigo}_{status}.xlsx',set(),set(),set())
    if request.args.get('export')=='pdf':
        from reportlab.lib.pagesizes import A4
        from reportlab.platypus import SimpleDocTemplate,Table
        stream=io.BytesIO();SimpleDocTemplate(stream,pagesize=A4).build([Table([headers]+data,repeatRows=1)]);stream.seek(0)
        return send_file(stream,as_attachment=True,download_name=f'divergencias_pecas_{inv.codigo}_{status}.pdf',mimetype='application/pdf')
    return jsonify(inventario=inv.codigo,status=status,linhas=data)

@bp.get('/etiquetas/<int:ident>')
def etiqueta(ident):
    pode(); part=db.get_or_404(PecaMestre,ident)
    if not part.etiqueta_foto: abort(404)
    return send_file(io.BytesIO(part.etiqueta_foto),mimetype=part.etiqueta_tipo or 'application/octet-stream')

@bp.route('/localizacoes',methods=['GET','POST'])
def localizacoes():
    pode('GESTOR')
    if request.method=='POST':
        code='-'.join(x.strip().upper() for x in [request.form.get('rua',''),request.form.get('prateleira',''),request.form.get('nivel',''),request.form.get('posicao','')] if x.strip())
        if not code: flash('Informe ao menos um componente da localização.','danger')
        else:
            try: db.session.add(LocalizacaoPeca(codigo=code,rua=request.form.get('rua',''),prateleira=request.form.get('prateleira',''),nivel=request.form.get('nivel',''),posicao=request.form.get('posicao','')));db.session.commit();flash('Localização cadastrada.','success')
            except IntegrityError: db.session.rollback();flash('Localização já existe.','danger')
    return render_template('pecas_inventario.html',page='estoque-pecas',tab='locais',rows=db.session.scalars(select(LocalizacaoPeca).order_by(LocalizacaoPeca.codigo)).all(),inv=active())
@bp.post('/inventarios/novo')
def novo():
    pode('GESTOR')
    if active(): flash('Já existe um inventário aberto.','warning');return redirect(url_for('.contagem',ident=active().id))
    inv=InventarioPecas(codigo='PEC-'+datetime.now().strftime('%Y%m%d%H%M%S'),nome=request.form.get('nome','Inventário de peças').strip()[:200] or 'Inventário de peças',aberto_por=g.usuario.login);db.session.add(inv);db.session.flush();audit('ABERTURA DE INVENTÁRIO',inv=inv);db.session.commit();return redirect(url_for('.contagem',ident=inv.id))
@bp.route('/inventarios/<int:ident>',methods=['GET','POST'])
def contagem(ident):
    pode('OPERADOR'); inv=db.get_or_404(InventarioPecas,ident)
    if request.method=='POST':
        if inv.status!='EM_CONFERENCIA': abort(409)
        referencia=request.form.get('referencia','').strip().upper()
        if not referencia: flash('A referencia lida na foto e obrigatoria.','danger')
        else:
            try:
                qty=int(request.form.get('quantidade',''))
                if qty<0: raise ValueError('Quantidade invalida.')
                evidence,evidence_type=image(request.files.get('evidencia'))
                if not evidence: raise ValueError('Anexe a foto da etiqueta.')
                db.session.add(LeituraInventarioPeca(inventario_id=inv.id,referencia=referencia[:120],quantidade=qty,evidencia=evidence,evidencia_tipo=evidence_type,conferido_por=g.usuario.login))
                audit('LEITURA DE REFERENCIA POR FOTO',inv=inv,novo={'referencia':referencia,'quantidade':qty},obs='Foto anexada como evidencia; sem cadastro mestre de peca.')
                db.session.commit();flash('Leitura registrada.','success')
            except ValueError as error: flash(str(error),'danger')
    rows=db.session.scalars(select(LeituraInventarioPeca).where(LeituraInventarioPeca.inventario_id==inv.id).order_by(LeituraInventarioPeca.id.desc())).all();return render_template('pecas_inventario.html',page='estoque-pecas',tab='contagem',inv=inv,rows=rows,pecas=[],locais=[])
@bp.post('/inventarios/<int:ident>/fechar')
def fechar(ident):
    pode('GESTOR');inv=db.get_or_404(InventarioPecas,ident)
    if inv.status!='AGUARDANDO_VALIDACAO': flash('Gere e decida as divergências antes de encerrar.','danger');return redirect(url_for('.divergencias',ident=ident))
    if db.session.scalar(select(func.count()).select_from(DivergenciaPeca).where(DivergenciaPeca.inventario_id==ident,DivergenciaPeca.status=='AGUARDANDO_ANALISE')): flash('Existem divergências aguardando análise.','danger');return redirect(url_for('.divergencias',ident=ident))
    inv.status='ENCERRADO';inv.encerrado_em=datetime.now();inv.encerrado_por=g.usuario.login;audit('ENCERRAMENTO DE INVENTÁRIO',inv=inv);db.session.commit();flash('Inventário encerrado; contagens preservadas.','success');return redirect(url_for('.divergencias',ident=ident))
@bp.post('/inventarios/<int:ident>/cancelar')
def cancelar(ident):
    pode('GESTOR');inv=db.get_or_404(InventarioPecas,ident)
    if inv.status!='EM_CONFERENCIA': flash('Somente inventarios em conferencia podem ser cancelados.','warning')
    else:
        inv.status='CANCELADO';inv.encerrado_em=datetime.now();inv.encerrado_por=g.usuario.login
        audit('CANCELAMENTO DE INVENTARIO',inv=inv,obs='Inventario cancelado; leituras e fotos preservadas para auditoria.')
        db.session.commit();flash('Inventario cancelado. Voce ja pode iniciar outro.','success')
    return redirect(url_for('.painel'))
@bp.get('/inventarios/<int:ident>/divergencias')
def divergencias(ident):
    pode();inv=db.get_or_404(InventarioPecas,ident); pcs=db.session.scalars(select(PecaMestre).where(PecaMestre.ativo.is_(True))).all(); totals=dict(db.session.execute(select(ContagemPeca.peca_id,func.sum(ContagemPeca.quantidade)).where(ContagemPeca.inventario_id==ident).group_by(ContagemPeca.peca_id)).all())
    if inv.status=='EM_CONFERENCIA':
        for p in pcs:
            physical=totals.get(p.id,0)
            if physical!=p.saldo_referencia: db.session.merge(DivergenciaPeca(inventario_id=ident,peca_id=p.id,saldo_referencia=p.saldo_referencia,saldo_fisico=physical))
        inv.status='AGUARDANDO_VALIDACAO';audit('DIVERGÊNCIAS GERADAS',inv=inv);db.session.commit()
    rows=db.session.scalars(select(DivergenciaPeca).where(DivergenciaPeca.inventario_id==ident).order_by(DivergenciaPeca.id)).all();return render_template('pecas_inventario.html',page='estoque-pecas',tab='divergencias',inv=inv,rows=rows)
@bp.post('/divergencias/<int:ident>')
def decidir_divergencia(ident):
    pode('GESTOR'); d=db.get_or_404(DivergenciaPeca,ident); decision=request.form.get('decisao')
    if decision not in ('APROVADA','REJEITADA') or not request.form.get('justificativa','').strip(): abort(400,description='Decisão e justificativa são obrigatórias.')
    d.status=decision;d.justificativa=request.form['justificativa'].strip();d.decidido_por=g.usuario.login;d.decidido_em=datetime.now();audit('DECISÃO DE DIVERGÊNCIA',d.peca,novo={'status':decision},obs=d.justificativa);db.session.commit();return redirect(url_for('.divergencias',ident=d.inventario_id))
@bp.get('/evidencias/<int:ident>')
def evidencia(ident):
    pode(); row=db.get_or_404(ContagemPeca,ident)
    if not row.evidencia: abort(404)
    return send_file(io.BytesIO(row.evidencia),mimetype=row.evidencia_tipo or 'application/octet-stream')


@bp.get('/leituras/<int:ident>/evidencia')
def evidencia_leitura(ident):
    pode(); row=db.get_or_404(LeituraInventarioPeca,ident)
    return send_file(io.BytesIO(row.evidencia),mimetype=row.evidencia_tipo or 'application/octet-stream')
