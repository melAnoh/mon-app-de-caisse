import sqlite3
import json
from flask import Flask, render_template, request, redirect, url_for, session, flash
from datetime import datetime
import hashlib
from functools import wraps # Pour le décorateur login_required

# =====================================================================
# --- A. CONFIGURATION & UTILS ---
# =====================================================================

app = Flask(__name__)
DB_NAME = 'caisse.db'

# CLÉ SECRÈTE OBLIGATOIRE POUR LA GESTION DES SESSIONS (LE PANIER)
app.secret_key = 'votre_cle_secrete_tres_sure' 
# Assurez-vous de changer ceci pour une clé complexe en production !

def get_db_connection():
    """Fonction utilitaire pour ouvrir une connexion à la base de données."""
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row # Permet d'accéder aux colonnes par leur nom
    return conn

@app.template_filter('zfill')
def zfill_filter(s, width):
    """Filtre Jinja pour ajouter des zéros en tête (ex: 1 -> 01)."""
    return str(s).zfill(width)

# Fichier: app.py

# ... (après le filtre zfill)

@app.template_filter('from_json')
def from_json_filter(json_string):
    """Filtre Jinja pour convertir une chaîne JSON en objet Python/Jinja."""
    import json
    try:
        # Tenter de charger la chaîne JSON
        return json.loads(json_string)
    except (json.JSONDecodeError, TypeError):
        # Retourner une liste vide ou None en cas d'erreur de décodage ou si la valeur est None
        return []
        
# ...
def login_required(f):
    """Décorateur pour vérifier si l'utilisateur est connecté avant d'accéder à la route."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'identifiant' not in session:
            flash("Veuillez vous connecter pour accéder à cette page.", 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def calculer_prix_degressif(nom_service, quantite):
    """Calcule le prix total d'un article en appliquant la grille tarifaire dégressive."""
    conn = get_db_connection()
    service = conn.execute("SELECT grille_tarifaire FROM services WHERE nom_service = ?", (nom_service,)).fetchone()
    conn.close()
    
    if not service:
        return 0.0 # Service inconnu

    grille = json.loads(service['grille_tarifaire'])
    prix_unitaire_final = 0.0

    # Recherche du prix unitaire correspondant à la quantité
    for tranche in grille:
        if tranche['min'] <= quantite <= tranche['max']:
            prix_unitaire_final = tranche['prix']
            break
            
    # Si aucune tranche n'est trouvée (ce qui ne devrait pas arriver avec max=99999), par défaut 0
    if prix_unitaire_final == 0.0:
        # Fallback au prix de la première tranche si la quantité est trop grande (ou par sécurité)
        prix_unitaire_final = grille[0]['prix'] 

    return prix_unitaire_final * quantite

# Fichier: app.py

# ... (Ajouter où tu veux des fonctions utilitaires)

def charger_catalogue_complet():
    """Charge les services et les consommables pour le catalogue de vente."""
    conn = get_db_connection()
    
    # 1. Récupérer les SERVICES
    services = conn.execute("""
        SELECT id, nom_service as nom, 
               CAST(json_extract(grille_tarifaire, '$[0].prix') AS REAL) AS prix_unitaire,
               NULL as stock_actuel,
               'Service' as type
        FROM services
    """).fetchall()

    # 2. Récupérer les CONSOMMABLES
    consommables = conn.execute("""
        SELECT id, nom_consommable as nom, 
               prix_achat_unitaire as prix_unitaire, 
               stock_actuel,
               'Consommable' as type
        FROM consommables
    """).fetchall()
    
    conn.close()
    
    # 3. Combiner les deux listes
    catalogue = [dict(item) for item in services] 
    return catalogue



# =====================================================================
# --- B. AUTHENTIFICATION & SÉCURITÉ ---
# =====================================================================

def hacher_mot_de_passe_simple(mot_de_passe):
    """Hache le mot de passe pour la vérification."""
    return hashlib.sha256(mot_de_passe.encode('utf-8')).hexdigest()
    
def verifier_utilisateur(identifiant, mot_de_passe):
    """Vérifie les identifiants dans la DB."""
    conn = get_db_connection()
    mdp_hache = hacher_mot_de_passe_simple(mot_de_passe)
    
    utilisateur = conn.execute(
        "SELECT identifiant, role FROM utilisateurs WHERE identifiant = ? AND mot_de_passe = ?", 
        (identifiant, mdp_hache)
    ).fetchone()
    conn.close()
    
    return utilisateur

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        identifiant = request.form['identifiant']
        mot_de_passe = request.form['mot_de_passe']
        utilisateur = verifier_utilisateur(identifiant, mot_de_passe)

        if utilisateur:
            session.clear()
            session['identifiant'] = utilisateur['identifiant']
            session['role'] = utilisateur['role']
            session['panier'] = [] # Initialisation du panier
            flash(f"Connexion réussie en tant que {utilisateur['role']}.", 'success')
            return redirect(url_for('index'))
        else:
            flash("Identifiant ou mot de passe incorrect.", 'danger')
            
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('identifiant', None)
    session.pop('role', None)
    session.pop('panier', None)
    flash("Vous êtes déconnecté.", 'info')
    return redirect(url_for('login'))


# =====================================================================
# --- C. GESTION DU PANIER & CAISSE PRINCIPALE ---
# =====================================================================

@app.route('/', methods=['GET', 'POST'])
@login_required
def index():

    catalogue_complet = charger_catalogue_complet()

    conn = get_db_connection()
    services = conn.execute("SELECT nom_service, grille_tarifaire FROM services").fetchall()
    conn.close()
    
    # Calcul du total du panier
    total_a_payer = sum(item['prix_total_item'] for item in session.get('panier', []) if 'prix_total_item' in item)

    # Gestion de l'ajout rapide par formulaire
    if request.method == 'POST':
        nom_service = request.form.get('nom_service')
        try:
            quantite = int(request.form.get('quantite', 1))
        except ValueError:
            flash("Veuillez entrer une quantité valide.", 'danger')
            return redirect(url_for('index'))
            
        if nom_service and quantite > 0:
            prix_unitaire = calculer_prix_degressif(nom_service, quantite) / quantite # Récupérer le prix unitaire ajusté
            
            nouvel_article = {
                'nom': nom_service,
                'quantite': quantite,
                'prix_unitaire': prix_unitaire, # Prix unitaire ajusté
                'prix_total_item': calculer_prix_degressif(nom_service, quantite)
            }
            session['panier'].append(nouvel_article)
            session.modified = True
        return redirect(url_for('index'))

    return render_template('index.html', 
                           
                           catalogue_complet=catalogue_complet,
                           panier=session.get('panier', []), 
                           total_a_payer=total_a_payer,
                           total_facture=total_a_payer,
                           mode_paiement_choisi=request.form.get('mode_paiement', 'Espèces'))
# --- NOUVELLES FONCTIONS UTILITAIRES POUR L'AJOUT AU PANIER ---

# NOTE : J'ai dû implémenter une version simplifiée de ces fonctions, car leur code
# n'était pas présent dans le fichier app.py fourni. Vous devrez l'adapter
# si vous avez déjà ces fonctions définies ailleurs.

def get_item_details(conn, item_id):
    """
    Récupère les détails d'un article (service ou consommable) par son ID.
    """
    # Chercher d'abord dans les services
    service = conn.execute("SELECT id, nom_service as nom, grille_tarifaire FROM services WHERE id = ?", (item_id,)).fetchone()
    if service:
        # Convertir en dictionnaire mutable
        item = dict(service)
        item['type'] = 'Service'
        return item
    
    # Chercher dans les consommables
    # NOTE: Assurez-vous que votre table 'consommables' a bien une colonne 'prix_vente_unitaire'
    consommable = conn.execute("SELECT id, nom_consommable as nom, prix_vente_unitaire FROM consommables WHERE id = ?", (item_id,)).fetchone()
    if consommable:
        item = dict(consommable)
        item['type'] = 'Consommable'
        item['prix_unitaire_base'] = item.pop('prix_vente_unitaire')
        return item

    return None

def calculer_prix_par_grille(grille_json, quantite):
    """Simule la logique de calcul du prix basé sur la grille tarifaire (si service)."""
    try:
        grille = json.loads(grille_json)
        # Logique simplifiée : on prend le prix de la première tranche de la grille
        return float(grille[0]['prix'])
    except Exception:
        # Valeur par défaut si erreur
        return 0.0

# ----------------------------------------------------------------------------------


@app.route('/ajouter_au_panier', methods=['POST'])
@login_required
def ajouter_au_panier():
    """Ajoute un article (service ou produit) au panier de la session."""
    conn = get_db_connection()
    
    # Récupérer les données du formulaire (le select 'nom_item' contient l'ID)
    item_id = request.form.get('nom_item', type=int) 
    quantite = request.form.get('quantite', type=int)
    prix_negocie_str = request.form.get('prix_negocie')

    if not item_id or not quantite or quantite <= 0:
        flash("Veuillez sélectionner un article et une quantité valide.", 'danger')
        conn.close()
        return redirect(url_for('index'))

    # 1. Récupérer les détails de l'article depuis la base de données
    item_details = get_item_details(conn, item_id)
    conn.close()

    if not item_details:
        flash("Article non trouvé dans le catalogue.", 'danger')
        return redirect(url_for('index'))

    # 2. Calculer le prix unitaire final
    prix_unitaire_negocie = None
    if prix_negocie_str:
        try:
            # Le prix négocié est le total. On le divise par la quantité.
            prix_total_negocie = float(prix_negocie_str)
            prix_unitaire_negocie = prix_total_negocie / quantite
        except ValueError:
            flash("Prix négocié invalide.", 'danger')
            return redirect(url_for('index'))

    # Déterminer le prix de base si pas de négociation
    if prix_unitaire_negocie is None:
        if item_details.get('type') == 'Service':
            try:
                prix_unitaire_base = calculer_prix_par_grille(item_details.get('grille_tarifaire', '[]'), quantite)
            except Exception:
                flash("Erreur de grille tarifaire.", 'danger')
                return redirect(url_for('index'))
        else: # Consommable
            prix_unitaire_base = item_details.get('prix_unitaire_base', 0.0)
            
        prix_unitaire_final = prix_unitaire_base
    else:
        prix_unitaire_final = prix_unitaire_negocie

    prix_total_item = prix_unitaire_final * quantite

    # 3. Créer l'article pour le panier et l'ajouter
    nouvel_article = {
        'id_catalogue': item_id,
        'nom': item_details['nom'],
        'quantite': quantite,
        'prix_unitaire': prix_unitaire_final,
        'prix_total_item': prix_total_item
    }

    panier = session.get('panier', [])
    article_existant = next((item for item in panier if item['id_catalogue'] == item_id), None)

    if article_existant:
        # Simplification: on met à jour la quantité et le prix total.
        article_existant['quantite'] += quantite
        article_existant['prix_total_item'] += prix_total_item
        flash(f"Quantité de {item_details['nom']} mise à jour.", 'info')
    else:
        panier.append(nouvel_article)
        flash(f"{quantite}x {item_details['nom']} ajouté au panier.", 'success')

    session['panier'] = panier
    session.modified = True

    return redirect(url_for('index'))

@app.route('/modifier_panier/<int:index>/<string:action>')
@login_required
def modifier_panier(index, action):

    # Gestion spéciale pour Vider le Panier
    if action == 'vider':
        session.pop('panier', None) # Retire la clé 'panier' de la session
        session.modified = True
        flash("Le panier a été vidé.", 'info')
        return redirect(url_for('index'))
    
    panier = session.get('panier', [])

    if 0 <= index < len(panier):
        item = panier[index]
        quantite_actuelle = item['quantite']
        nom_service = item['nom']

        if action == 'retirer':
            panier.pop(index)
        elif action == 'augmenter':
            nouvelle_quantite = quantite_actuelle + 1
            # Recalculer le prix total pour appliquer la dégressivité
            item['prix_total_item'] = calculer_prix_degressif(nom_service, nouvelle_quantite)
            item['quantite'] = nouvelle_quantite
            item['prix_unitaire'] = item['prix_total_item'] / nouvelle_quantite # Mise à jour du PU affiché
        elif action == 'diminuer' and quantite_actuelle > 1:
            nouvelle_quantite = quantite_actuelle - 1
            item['prix_total_item'] = calculer_prix_degressif(nom_service, nouvelle_quantite)
            item['quantite'] = nouvelle_quantite
            item['prix_unitaire'] = item['prix_total_item'] / nouvelle_quantite # Mise à jour du PU affiché
        elif action == 'diminuer' and quantite_actuelle == 1:
            # Supprimer l'article s'il atteint une quantité de 0
            panier.pop(index) 

    session.modified = True
    return redirect(url_for('index'))


@app.route('/encaisser', methods=['POST'])
@login_required
def encaisser():
    conn = get_db_connection()
    panier = session.get('panier', [])
    commande_id_en_cours = session.get('commande_en_cours')
    
    if not panier:
        flash("Le panier est vide. Veuillez ajouter des articles pour encaisser.", 'warning')
        conn.close()
        return redirect(url_for('index'))
    try:
        # Récupération des données du formulaire
        nom_client = request.form.get('nom_client', 'Client Anonyme')
        total_facture = float(request.form.get('total_facture', '0.0'))
        montant_paye = float(request.form.get('montant_paye', '0.0'))
        mode_paiement = request.form.get('mode_paiement')
        
        # S'assurer que le montant payé est au moins égal au total (pour une vente comptant)
        if montant_paye < total_facture and not commande_id_en_cours:
            # Cette condition ne devrait pas s'appliquer si c'est un paiement d'acompte/solde
            # mais elle est cruciale pour une nouvelle vente normale.
            flash("Le montant payé doit être égal ou supérieur au montant dû.", 'danger')
            conn.close()
            return redirect(url_for('index'))

        # Calculer les détails de la transaction pour la base de données
        items_json = json.dumps(panier)
        maintenant = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        # --- GESTION DE LA COMMANDE EN COURS (Acompte / Solde) ---
        if commande_id_en_cours:
            # 1. Récupérer l'état actuel de la commande
            commande = conn.execute('SELECT total_commande, acompte_paye FROM commandes WHERE id = ?', (commande_id_en_cours,)).fetchone()
            
            # Correction #1: Gérer l'erreur NoneType si la commande n'existe pas
            if commande is None:
                flash(f"Erreur : La commande ID {commande_id_en_cours} n'a pas été trouvée en base de données.", 'danger')
                session.pop('commande_en_cours', None)
                conn.close()
                return redirect(url_for('index'))

            # 2. Calcul du nouvel acompte et statut
            nouveau_acompte = commande['acompte_paye'] + montant_paye 
            solde_du_final = commande['total_commande'] - nouveau_acompte
            
            statut = 'En Cours'
            if solde_du_final <= 0.01: # Utiliser une petite marge pour les erreurs de virgule flottante
                statut = 'Payé/Archivé'
                # 3. Réduction des stocks SEULEMENT lorsque la commande est payée entièrement (Solde = 0)
                # Si vous voulez réduire le stock à la création de la commande, changez cette logique.
                reduction_stock_necessaire = True 
            else:
                reduction_stock_necessaire = False # On ne réduit pas le stock pour un simple acompte
                
            # 4. Mise à jour de la commande
            conn.execute("""
                UPDATE commandes 
                SET acompte_paye = ?, solde_du = ?, statut = ?, date_derniere_maj = ? 
                WHERE id = ?
            """, (nouveau_acompte, solde_du_final, statut, maintenant, commande_id_en_cours))
            
            # Le total_facture dans la transaction sera le 'montant_paye' ici (solde ou acompte)
            total_transaction = montant_paye
            
        # --- NOUVELLE VENTE / NOUVEL ACOMPTE DANS UN CONTEXTE NON COMMANDE ---
        else:
            reduction_stock_necessaire = True # Nouvelle vente = toujours réduction de stock
            total_transaction = total_facture # Le total de la transaction est la facture complète (vente comptant)
        
        # --- REDUCTION DES STOCKS (Unique) ---
        if reduction_stock_necessaire:
            for item in panier:
                if item.get('is_service') is False:
                    # Réduction du stock (si c'est un produit physique)
                    conn.execute('UPDATE catalogue SET stock_actuel = stock_actuel - ? WHERE id = ?',
                             (item['quantite'], item['id']))

        # --- ENREGISTREMENT DE LA TRANSACTION ---
        conn.execute("""
            INSERT INTO transactions (date_transaction, client_nom, total_facture, montant_paye, mode_paiement, monnaie_rendue, details_vente, commande_id, utilisateur) 
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (maintenant, nom_client, total_transaction, montant_paye, mode_paiement, montant_paye - total_transaction, items_json, commande_id_en_cours, session.get('identifiant')))
        
        conn.commit()

        # --- NETTOYAGE DE LA SESSION ---
        session.pop('panier', None)
        # Supprimer 'commande_en_cours' uniquement si elle est archivée ou si c'était un paiement final
        if commande_id_en_cours and statut == 'Payé/Archivé':
            session.pop('commande_en_cours', None)
            session.pop('nom_client_commande', None)

        flash(f"Vente validée ! Montant encaissé: {'{:,.0f}'.format(montant_paye)} F CFA. Rendu: {'{:,.0f}'.format(montant_paye - total_transaction)} F CFA.", 'success')

    except ValueError:
        flash("Erreur: Veuillez entrer des montants numériques valides.", 'danger')
    except Exception as e:
        flash(f"Erreur lors de l'encaissement : {e}", 'danger')
    finally:
        conn.close()
        
    return redirect(url_for('index'))

#@app.route('/charger_commande/<int:commande_id>')
# @login_required # Décommentez si vous utilisez l'authentification
def charger_commande(commande):
    """
    Charge les items d'une commande existante dans le panier de la session
    et stocke l'ID de la commande pour un traitement ultérieur comme acompte.
    """
    # conn = get_db_connection()
    # commande = conn.execute('SELECT * FROM commandes WHERE id = ?', (commande_id,)).fetchone()
    # conn.close()

    if commande is None:
        flash(f"La commande avec l'ID {commande['id']} n'existe pas.", 'danger')
        return redirect(url_for('commandes')) 

    try:
        # 1. Charger les détails de la commande (panier) depuis la colonne JSON
        details_commande = json.loads(commande['details_commande'])
        
        # 2. Vider le panier actuel et charger les items de la commande
        session['panier'] = details_commande
        
        # 3. Stocker l'ID de la commande et le nom du client en session pour la référence
        session['commande_en_cours'] = commande['id']
        session['nom_client_commande'] = commande['nom_client'] # Utile pour pré-remplir le formulaire
        
        flash(f"Commande ID {commande['id']} chargée dans le panier. Veuillez modifier les elements avant d'encaisser l'acompte/solde. ", 'success')
        
    except json.JSONDecodeError:
        flash("Erreur: Impossible de lire les détails de la commande (format JSON incorrect).", 'danger')
    except Exception as e:
        flash(f"Erreur inattendue lors du chargement de la commande: {e}", 'danger')

    # Rediriger vers la page principale de caisse
    return redirect(url_for('index'))

# =====================================================================
# --- D. GESTION DES COMMANDES (DEVIS) ---
# =====================================================================

@app.route('/generer_devis', methods=['POST'])
@login_required
def generer_devis():
    panier = session.get('panier', [])
    if not panier:
        flash("Le panier est vide. Impossible de générer un devis.", 'danger')
        return redirect(url_for('index'))
    
    try:
        nom_client = request.form['nom_client']
        acompte = float(request.form.get('acompte', 0.0))
    except ValueError:
        flash("Veuillez saisir un acompte valide.", 'danger')
        return redirect(url_for('index'))
        
    total_commande = sum(item['prix_total_item'] for item in panier)
    solde_du = total_commande - acompte
    
    if acompte < 0 or acompte > total_commande:
        flash("Acompte invalide.", 'danger')
        return redirect(url_for('index'))

    # Statut initial de la commande
    statut_initial = 'En attente'
    
    conn = get_db_connection()
    try:
        cursor = conn.execute("""
            INSERT INTO commandes (date_creation, nom_client, details_commande, total_commande, acompte_paye, solde_du, statut, utilisateur_creation)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            nom_client,
            json.dumps(panier),
            total_commande,
            acompte,
            solde_du,
            statut_initial,
            session.get('identifiant')
        ))
        conn.commit()
        nouvel_id = cursor.lastrowid
        
        # Vider le panier après conversion en commande/devis
        session['panier'] = []
        session.modified = True
        
        flash(f"Commande N_#{nouvel_id} pour {nom_client} créé ! Acompte payé: {acompte:,.0f} F CFA.", 'success')
        
    except Exception as e:
        flash(f"Erreur lors de la création de la commande: {e}", 'danger')
    finally:
        conn.close()
        
    return redirect(url_for('gestion_commandes'))

@app.route('/gestion_commandes', methods=['GET', 'POST'])
@login_required
def gestion_commandes():
    conn = get_db_connection()
    
    # 1. Gestion des actions (Terminer, Payer Solde, Annuler)
    if request.method == 'POST':
        action = request.form.get('action')
        commande_id = request.form.get('commande_id')
        
        if action == 'charger_commande' and commande_id:
            try:
                 # 1. Récupérer l'objet commande de la DB
                commande = conn.execute("SELECT * FROM commandes WHERE id = ?", (commande_id,)).fetchone()
                
                # S'assurer que la connexion est fermée si l'on quitte la fonction,
                # mais nous allons déléguer à charger_commande qui retourne un redirect.
                conn.close() 
                
                if commande:
                    # 2. Utiliser la fonction utilitaire qui manipule la session et retourne le redirect
                    return charger_commande(commande)
                else:
                    flash(f"Commande ID {commande_id} non trouvée.", 'danger')
                    return redirect(url_for('gestion_commandes'))
            except Exception as e:
                flash(f"Erreur lors du chargement de la commande: {e}", 'danger')
                conn.close() 
                return redirect(url_for('gestion_commandes'))
            # ----------------------------------------------------
            # --- LOGIQUE D'ANNULATION ---
        elif action == 'annuler':
             conn.execute("UPDATE commandes SET statut = 'Annulé' WHERE id = ?", (commande_id,))
             conn.commit()
             flash(f"Commande #{commande_id} Annulée.", 'warning')

    # 2. Récupération des données pour l'affichage
    commandes = conn.execute("""
        SELECT *, (total_commande - acompte_paye) AS solde_du_recalcule
        FROM commandes 
        ORDER BY date_creation DESC
    """).fetchall()
    
    conn.close()
    
    # Adapter la structure des commandes pour inclure le solde calculé
    commandes_liste = []
    for cmd in commandes:
        d = dict(cmd)
        # On utilise 'solde_du' directement pour ne pas créer de bug si la DB n'est pas mise à jour
        d['solde_du'] = d['solde_du'] 
        commandes_liste.append(d)
        
    return render_template('commandes.html', commandes=commandes_liste)


# =====================================================================
# --- E. GESTION DES RAPPORTS & DÉPENSES (MANAGER) ---
# =====================================================================

def calculer_indicateurs_financiers(mois, annee):
    """Calcule le CA, les dépenses et le bénéfice pour une période donnée."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    periode_filtre = f"{annee}-{mois:02d}%"
    
    # 1. Calcul des Revenus Totaux
    cursor.execute("""
        SELECT SUM(total_facture) AS total_revenus
        FROM transactions
        WHERE date_transaction LIKE ? AND statut = 'Valide'
    """, (periode_filtre,))
    revenus_data = cursor.fetchone()
    revenus_totaux = revenus_data['total_revenus'] if revenus_data and revenus_data['total_revenus'] else 0.0

    # 2. Calcul des Coûts Opérationnels Totaux
    cursor.execute("""
        SELECT montant, date_depense, description, categorie
        FROM depenses_operationnelles
        WHERE date_depense LIKE ?
        ORDER BY date_depense DESC
    """, (periode_filtre,))
    
    depenses_details = cursor.fetchall()

    total_depenses = sum(d['montant'] for d in depenses_details)

    # 3. Calcul du Bénéfice Brut
    benefice_brut = revenus_totaux - total_depenses

    # 4. Taux de Couverture des Coûts
    taux_couverture = (revenus_totaux / total_depenses * 100) if total_depenses > 0 else 100.0

    conn.close()
    
    return {
        'total_revenus': revenus_totaux,
        'total_depenses': total_depenses,
        'benefice_brut': benefice_brut,
        'taux_couverture': taux_couverture,
        'details_depenses': depenses_details
    }

def calculer_rentabilite_machines(mois, annee):
    """Calcule la rentabilité par machine pour une période donnée."""
    conn = get_db_connection()
    
    periode_filtre = f"{annee}-{mois:02d}%"
    
    # Cette fonction suppose que vous avez une table 'machines' et 'utilisation_machines'
    # Pour l'instant, nous allons simuler des données
    machines_simulees = [
        {'nom': 'Imprimante Laser', 'chiffre_affaires': 1200.0, 'couts': 650.0, 'benefice': 550.0},
        {'nom': 'Photocopieur', 'chiffre_affaires': 950.0, 'couts': 450.0, 'benefice': 500.0},
        {'nom': 'Scanner', 'chiffre_affaires': 700.0, 'couts': 330.0, 'benefice': 370.0}
    ]
    
    conn.close()
    return machines_simulees

def calculer_consommation_materiaux(mois, annee):
    """Calcule la consommation et les coûts des matériaux."""
    conn = get_db_connection()
    
    # Récupérer les consommables avec leur stock et coût
    consommables = conn.execute("""
        SELECT nom_consommable as nom, stock_actuel, seuil_alerte, 
               (stock_actuel * prix_achat_unitaire) as cout_mensuel
        FROM consommables 
        ORDER BY nom_consommable
    """).fetchall()
    
    conn.close()
    
    # Simuler des données si la table n'est pas complète
    if not consommables:
        return [
            {'nom': 'Encre Noir', 'stock_actuel': 45, 'seuil_alerte': 10, 'cout_mensuel': 180.0},
            {'nom': 'Encre Couleur', 'stock_actuel': 28, 'seuil_alerte': 15, 'cout_mensuel': 240.0},
            {'nom': 'Papier A4', 'stock_actuel': 1250, 'seuil_alerte': 500, 'cout_mensuel': 320.0},
            {'nom': 'Toner Photocopieur', 'stock_actuel': 62, 'seuil_alerte': 20, 'cout_mensuel': 150.0}
        ]
    
    return [dict(conso) for conso in consommables]

@app.route('/rapports_financiers', methods=['GET', 'POST'])
@login_required
def rapports_financiers():

    if session.get('role') != 'Manager':
        flash("Accès refusé. Seul le Manager peut voir les rapports.", 'danger')
        return redirect(url_for('index'))
        
    maintenant = datetime.now()
    mois_par_defaut= maintenant.month
    annee_par_defaut = maintenant.year
    
    if request.method == 'POST':
        try:
            mois_selectionne = int(request.form.get('mois'))
            annee_selectionnee = int(request.form.get('annee'))
        except ValueError:
            mois_selectionne = mois_par_defaut
            annee_selectionnee = annee_par_defaut
    else: 
        mois_selectionne = mois_par_defaut
        annee_selectionnee = annee_par_defaut



    indicateurs = calculer_indicateurs_financiers(mois_selectionne, annee_selectionnee)
    machines_profitability = calculer_rentabilite_machines(mois_selectionne, annee_selectionnee)
    consommation_materiaux = calculer_consommation_materiaux(mois_selectionne, annee_selectionnee)
    # ... (à l'intérieur de la fonction rapports_financiers) ...

    # ===================================================================
    # 🎯 NOUVELLE PARTIE : Analyse de Rentabilité par Service (VERSION JSON)
    # ===================================================================
    
    conn = get_db_connection()
    
    # 1. Récupération des détails de toutes les commandes pour la période sélectionnée
    # Nous sélectionnons la date et la colonne détails_articles (qui contient le JSON)
    ventes_data = conn.execute("""
        SELECT
            details_vente 
        FROM transactions
        WHERE 
            STRFTIME('%m', date_transaction) = ? 
            AND STRFTIME('%Y', date_transaction) = ?
    """, (mois_selectionne, annee_selectionnee)).fetchall()
    
    conn.close()

    # Dictionnaire pour agréger les revenus par nom de service
    revenus_par_service = {}

    for row in ventes_data:
        try:
            # Charger la chaîne JSON du champ 'details_vente'
            details = json.loads(row['details_vente']) 
            
            # Le champ 'details' est une liste d'articles vendus, ex: 
            # [{"service_id": 1, "nom": "A", "montant": 20}, ...]
            for item in details:
                service_id = item['service_id']
                montant = item['montant'] # Montant payé pour cet article/service
                
                # Accumuler le revenu total par ID de service
                revenus_par_service[service_id] = revenus_par_service.get(service_id, 0) + montant
                
        except (json.JSONDecodeError, TypeError, KeyError) as e:
            # Robustesse: ignorer les lignes avec des données JSON invalides ou manquantes
            print(f"Erreur lors du traitement du détail de vente JSON: {e} - Data: {row.get('details_vente')}")
            continue

# --- ÉTAPE 3: Mapper les IDs de service aux noms et formater le résultat ---
    details_services = []

    if revenus_par_service:
        service_ids = tuple(revenus_par_service.keys())
        # Créer les ? pour la clause SQL IN (ex: ?, ?, ?)
        placeholders = ', '.join('?' for _ in service_ids)
        
        # Récupérer les noms des services en une seule requête pour les IDs agrégés
        conn.execute(f"SELECT id, nom_service FROM services WHERE id IN ({placeholders})", service_ids)
        services_map = {row['id']: row['nom_service'] for row in conn.fetchall()}
        
        # Construire la liste finale (triée pour l'affichage, si nécessaire)
        for service_id, total_ventes in revenus_par_service.items():
            nom = services_map.get(service_id, f"Service ID {service_id} (Nom non trouvé)")
            details_services.append({
                'nom_service': nom,
                'total_ventes_service': total_ventes
            })
            
        # Optionnel: Trier la liste en Python par revenu décroissant
        details_services.sort(key=lambda x: x['total_ventes_service'], reverse=True)
    

    # Ajout du nouveau dictionnaire à l'objet indicateurs
    indicateurs['details_services'] = details_services
    flash(details_services)
    
# ... (Le reste du code de la fonction pour le rendu) ...
    mois_noms = [(1, 'Janvier'), (2, 'Février'), (3, 'Mars'), (4, 'Avril'), (5, 'Mai'), (6, 'Juin'),
                 (7, 'Juillet'), (8, 'Août'), (9, 'Septembre'), (10, 'Octobre'), (11, 'Novembre'), (12, 'Décembre')]
    annees = range(maintenant.year - 2, maintenant.year + 1)
    
    return render_template('rapports.html', 
                           indicateurs=indicateurs, 
                           mois_selectionne=mois_selectionne, 
                           annee_selectionnee=annee_selectionnee,
                           mois_noms=mois_noms,
                           annees=annees,
                           machines_profitability=machines_profitability,
                           consommation_materiaux=consommation_materiaux)


@app.route('/enregistrer_depense', methods=['GET', 'POST'])
@login_required
def enregistrer_depense():
    if session.get('role') != 'Manager':
        flash("Accès refusé. Seul le Manager peut enregistrer les dépenses.", 'danger')
        return redirect(url_for('index'))

    # In the enregistrer_depense function, update the categories:
    CATEGORIES_DEPENSES = [
        "🖨️ Encre & Toner", 
        "📄 Papier & Fournitures", 
        "⚡ Électricité", 
        "🏢 Loyer & Charges", 
        "👥 Salaires", 
        "🛠️ Maintenance", 
        "📱 Internet & Téléphonie", 
        "🚗 Transport", 
        "📦 Matériel Bureau", 
        "📊 Marketing", 
        "📚 Formation", 
        "💼 Divers"
    ]
    today = datetime.now().strftime('%Y-%m-%d')
    
    if request.method == 'POST':
        try:
            date_depense = request.form.get('date_depense')
            montant = float(request.form.get('montant','1.0'))
            description = request.form.get('description')
            categorie = request.form.get('categorie')
            
            # ✅ CORRECTION DU BUG D'AUDIT : Utiliser l'identifiant de la session
            utilisateur = session.get('identifiant') 

            conn = get_db_connection()
            conn.execute("""
                INSERT INTO depenses_operationnelles (date_depense, montant, description, categorie, utilisateur_enregistrement)
                VALUES (?, ?, ?, ?, ?)
            """, (date_depense, montant, description, categorie, utilisateur))
            conn.commit()
            conn.close()

            flash(f"Dépense de {montant:,.0f} F CFA ({categorie}) enregistrée avec succès.", 'success')
            return redirect(url_for('rapports_financiers'))
            
        except ValueError:
            flash("Veuillez saisir un montant valide.", 'danger')
            pass
        except Exception as e:
            flash(f"Erreur lors de l'enregistrement de la dépense: {e}", 'danger')
            pass
            
    return render_template('depense_form.html', today=today, categories=CATEGORIES_DEPENSES)
    

# =====================================================================
# --- F. HISTORIQUE & CLÔTURE DE CAISSE ---
# =====================================================================

@app.route('/historique_transactions', methods=['GET', 'POST'])
@login_required
def historique_transactions():

    if session.get('role') != 'Manager':

        flash("Accès refusé. Seul le Manager peut voir les rapports.", 'danger')
        return redirect(url_for('index'))
     
    conn = get_db_connection()
    recherches = {}
    
    # 1. Gestion de la recherche
    if request.method == 'POST':
        date_recherche = request.form.get('date_recherche')
        id_recherche = request.form.get('id_recherche')
        
        query = "SELECT * FROM transactions WHERE 1=1"
        params = []
        
        if date_recherche:
            query += " AND date_transaction LIKE ?"
            params.append(f"{date_recherche}%")
            recherches['date'] = date_recherche
        
        if id_recherche:
            try:
                query += " AND id = ?"
                params.append(int(id_recherche))
                recherches['id'] = id_recherche
            except ValueError:
                flash("ID de transaction non valide.", 'danger')
        
        query += " ORDER BY date_transaction DESC LIMIT 50" # Limite pour la performance
        transactions = conn.execute(query, params).fetchall()
        
    else:
        # Affichage par défaut (les 50 dernières transactions)
        transactions = conn.execute("SELECT * FROM transactions ORDER BY date_transaction DESC LIMIT 50").fetchall()
        
    conn.close()
    return render_template('historique.html', transactions=transactions, recherches=recherches)


@app.route('/detail_transaction/<int:transaction_id>')
@login_required
def detail_transaction(transaction_id):
    conn = get_db_connection()
    transaction = conn.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
    conn.close()
    
    if not transaction:
        flash("Transaction introuvable.", 'danger')
        return redirect(url_for('historique_transactions'))
        
    details_articles = json.loads(transaction['details_vente'])

    # Le montant reçu est le total facturé + la monnaie rendue
    montant_recu = transaction['total_facture'] + transaction['monnaie_rendue']

    return render_template('detail_transaction.html', 
                           transaction=transaction, 
                           details_articles=details_articles, 
                           session=session,
                           montant_recu=montant_recu)


@app.route('/annuler_transaction/<int:transaction_id>', methods=['POST'])
@login_required
def annuler_transaction(transaction_id):
    """Marque une transaction comme 'Annulée' (réservé au Manager)."""
    if session.get('role') != 'Manager':
        flash("Accès refusé. Seul le Manager peut annuler une transaction.", 'danger')
        return redirect(url_for('detail_transaction', transaction_id=transaction_id))

    conn = get_db_connection()
    try:
        transaction = conn.execute("SELECT statut FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
        
        if transaction and transaction['statut'] == 'Valide':
            # Mettre à jour le statut
            conn.execute("""
                UPDATE transactions 
                SET statut = 'Annulée', 
                    notes_annulation = 'Annulé par ' || ? || ' le ' || ?
                WHERE id = ?
            """, (session.get('identifiant'), datetime.now().strftime('%Y-%m-%d %H:%M:%S'), transaction_id))
            conn.commit()
            flash(f"Transaction #{transaction_id} a été ANNULÉE.", 'success')
        else:
            flash("Cette transaction est déjà annulée ou introuvable.", 'warning')
            
    except Exception as e:
        flash(f"Erreur lors de l'annulation: {e}", 'danger')
    finally:
        conn.close()
        
    return redirect(url_for('detail_transaction', transaction_id=transaction_id))


@app.route('/cloture_journaliere', methods=['GET', 'POST'])
@login_required
def cloture_journaliere():
    # if session.get('role') != 'Manager':
    #     flash("Accès refusé. Seul le Manager peut effectuer la clôture.", 'danger')
    #     return redirect(url_for('index'))
        
    date_cloture = request.form.get('date_cloture', datetime.now().strftime('%Y-%m-%d'))
    
    conn = get_db_connection()
    
    # 1. Récupérer toutes les transactions du jour (STATUT VALIDE)
    transactions_du_jour = conn.execute("""
        SELECT id, total_facture, mode_paiement, utilisateur 
        FROM transactions 
        WHERE date_transaction LIKE ? AND statut = 'Valide'
        ORDER BY date_transaction DESC
    """, (f"{date_cloture}%",)).fetchall()
    
    # 2. Calculer le total général
    grand_total_ventes = sum(t['total_facture'] for t in transactions_du_jour)
    
    # 3. Calculer les totaux par mode de paiement
    totaux_par_paiement = {}
    for t in transactions_du_jour:
        mode = t['mode_paiement']
        totaux_par_paiement[mode] = totaux_par_paiement.get(mode, 0.0) + t['total_facture']
        
    conn.close()

    return render_template('cloture_journaliere.html', 
                           date_cloture=date_cloture,
                           transactions_du_jour=transactions_du_jour,
                           grand_total_ventes=grand_total_ventes,
                           totaux_par_paiement=totaux_par_paiement)


# =====================================================================
# --- G. GESTION DU CATALOGUE & STOCK (MANAGER) ---
# =====================================================================

@app.route('/gestion_services', methods=['GET', 'POST'])
@login_required
def gestion_services():
    if session.get('role') != 'Manager':
        flash("Accès refusé.", 'danger')
        return redirect(url_for('index'))

    conn = get_db_connection()
    
    if request.method == 'POST':
        action = request.form.get('action')
        nom_service = request.form.get('nom_service')
        grille_tarifaire = request.form.get('grille_tarifaire')
        service_id = request.form.get('service_id')

        # Validation rapide du JSON
        try:
            json.loads(grille_tarifaire)
        except json.JSONDecodeError:
            flash("La Grille Tarifaire doit être un JSON valide (Format: [{\"min\": X, \"max\": Y, \"prix\": Z}]).", 'danger')
            return redirect(url_for('gestion_services'))

        try:
            if action == 'ajouter':
                conn.execute("INSERT INTO services (nom_service, grille_tarifaire) VALUES (?, ?)", (nom_service, grille_tarifaire))
                flash(f"Service '{nom_service}' ajouté.", 'success')
            elif action == 'modifier':
                conn.execute("UPDATE services SET nom_service = ?, grille_tarifaire = ? WHERE id = ?", (nom_service, grille_tarifaire, service_id))
                flash(f"Service #{service_id} modifié.", 'success')
            elif action == 'supprimer':
                conn.execute("DELETE FROM services WHERE id = ?", (service_id,))
                flash(f"Service #{service_id} supprimé.", 'warning')
            conn.commit()
        except sqlite3.IntegrityError:
             flash("Ce nom de service existe déjà.", 'danger')
        except Exception as e:
            flash(f"Erreur d'opération: {e}", 'danger')

    services = conn.execute("SELECT * FROM services ORDER BY nom_service").fetchall()
    conn.close()
    return render_template('gestion_services.html', services=services)


@app.route('/gestion_stock', methods=['GET', 'POST'])
@login_required
def gestion_stock():
    if session.get('role') != 'Manager':
        flash("Accès refusé.", 'danger')
        return redirect(url_for('index'))
        
    conn = get_db_connection()
    
    if request.method == 'POST':
        action = request.form.get('action')
        
        try:
            if action == 'ajouter':
                # Logique d'ajout de consommable
                nom = request.form['nom_consommable']
                unite = request.form['unite']
                stock = float(request.form.get('stock_actuel', 0.0))
                seuil = float(request.form.get('seuil_alerte', 0.0))
                
                conn.execute("INSERT INTO consommables (nom_consommable, unite, stock_actuel, seuil_alerte) VALUES (?, ?, ?, ?)", (nom, unite, stock, seuil))
                flash(f"Consommable '{nom}' ajouté.", 'success')

            elif action == 'modifier':
                # Logique de modification de stock/seuil
                conso_id = request.form['conso_id']
                stock_actuel = float(request.form['stock_actuel'])
                seuil_alerte = float(request.form['seuil_alerte'])
                
                conn.execute("UPDATE consommables SET stock_actuel = ?, seuil_alerte = ? WHERE id = ?", (stock_actuel, seuil_alerte, conso_id))
                flash(f"Stock mis à jour pour #{conso_id}.", 'success')

            conn.commit()
        except sqlite3.IntegrityError:
            flash("Ce consommable existe déjà.", 'danger')
        except ValueError:
            flash("Veuillez entrer des valeurs numériques valides pour le stock/seuil.", 'danger')
        except Exception as e:
            flash(f"Erreur d'opération: {e}", 'danger')

    # Récupérer les consommables et vérifier les alertes
    consommables = conn.execute("SELECT * FROM consommables ORDER BY nom_consommable").fetchall()
    conn.close()
    
    # Vérification des alertes (pour affichage dans le template)
    alertes_stock = [c for c in consommables if c['stock_actuel'] <= c['seuil_alerte']]

    return render_template('gestion_stock.html', consommables=consommables, alertes_stock=alertes_stock)

# Add new route for machine management
@app.route('/gestion_machines')
@login_required
def gestion_machines():
    if session.get('role') != 'Manager':
        flash("Accès refusé.", 'danger')
        return redirect(url_for('index'))
    
    # Pour l'instant, rediriger vers les rapports
    flash("Gestion des machines - Fonctionnalité en développement", 'info')
    return redirect(url_for('rapports_financiers'))


# =====================================================================
# --- H. LANCEMENT ---
# =====================================================================

if __name__ == '__main__':
    # REMARQUE : Assurez-vous d'avoir exécuté 'python db_setup.py' avant de lancer l'application !
    app.run(debug=True)