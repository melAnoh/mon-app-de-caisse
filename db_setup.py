import sqlite3
import hashlib
import json
from datetime import datetime

# =====================================================================
# --- A. CONFIGURATION GLOBALE ---
# =====================================================================

# Nom du fichier de la base de données SQLite
DB_NAME = 'caisse.db'

# Fonction d'utilitaire de hachage (doit être la même que dans app.py)
def hacher_mot_de_passe_simple(mot_de_passe):
    """
    Hache le mot de passe pour le stocker en toute sécurité. 
    REMARQUE : Utilisation de SHA-256 (plus sûr que le stockage en clair).
    """
    return hashlib.sha256(mot_de_passe.encode('utf-8')).hexdigest()

# =====================================================================
# --- B. CRÉATION DES TABLES ---
# =====================================================================

def setup_database():
    """
    Fonction principale pour créer la base de données SQLite et toutes les tables.
    """
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    # --- 1. TABLE 'utilisateurs' (Authentification) ---
    # Pour gérer les accès (Manager et Employé).
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS utilisateurs (
        id INTEGER PRIMARY KEY,
        identifiant TEXT NOT NULL UNIQUE,
        mot_de_passe TEXT NOT NULL,
        role TEXT NOT NULL, -- 'Manager' ou 'Employé'
        date_creation TEXT DEFAULT CURRENT_TIMESTAMP,
        actif INTEGER DEFAULT 1 -- 1 = actif, 0 = désactivé
    )
    """)
    
    # --- 2. TABLE 'services' (Catalogue & Tarification Dégressive) ---
    # Stocke les services proposés avec leur grille tarifaire en JSON.
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS services (
        id INTEGER PRIMARY KEY,
        nom_service TEXT NOT NULL UNIQUE,
        grille_tarifaire TEXT NOT NULL, -- Structure JSON pour la tarification dégressive
        categorie TEXT DEFAULT 'Général',
        actif INTEGER DEFAULT 1,
        date_creation TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # --- 3. TABLE 'transactions' (Historique/Facturation) ---
    # Enregistrement des ventes finales (y compris celles issues des commandes payées).
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY,
        date_transaction TEXT NOT NULL,
        details_vente TEXT NOT NULL,      -- Détails du panier en JSON
        total_facture REAL NOT NULL,
        montant_paye REAL NOT NULL,
        mode_paiement TEXT,               -- (Espèces, Mobile Money, Carte)
        monnaie_rendue REAL,
        utilisateur TEXT,                 -- Identifiant du vendeur
        statut TEXT DEFAULT 'Valide',     -- Statut (Valide, Annulée)
        notes_annulation TEXT,            -- Info d'annulation (si applicable)
        numero_facture TEXT UNIQUE,       -- Numéro de facture unique
        client_nom TEXT,                  -- Nom du client (optionnel)
        client_contact TEXT,               -- Contact du client (optionnel)
        commande_id INTEGER,  -- NOUVEAU: ID de la commande liée (peut être NULL)
        FOREIGN KEY(id) REFERENCES commandes(id)
    )
    """)

    # --- 4. TABLE 'commandes' (Devis et Travaux en Attente) ---
    # Suivi des commandes longues qui ne sont pas des transactions immédiates.
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS commandes (
        id INTEGER PRIMARY KEY,
        date_creation TEXT NOT NULL,
        actif INTEGER DEFAULT 1, -- Pour archiver ou désactiver une commande
        nom_client TEXT NOT NULL,
        contact_client TEXT,
        details_commande TEXT NOT NULL,   -- Détails du devis/commande en JSON
        total_commande REAL NOT NULL,
        date_derniere_maj TEXT ,
        acompte_paye REAL DEFAULT 0.0,
        solde_du REAL NOT NULL,           -- Total - Acompte
        statut TEXT NOT NULL,             -- (En attente, Terminé, Payé/Archivé, Annulé)
        utilisateur_creation TEXT,
        date_limite TEXT,                 -- Date limite pour terminer la commande
        notes TEXT,                       -- Notes supplémentaires
        transaction_associee INTEGER,     -- Référence à la transaction finale
        FOREIGN KEY (transaction_associee) REFERENCES transactions(id)
    )
    """)

    # --- 5. TABLE 'depenses_operationnelles' (Coûts d'Exploitation) ---
    # Enregistrement des dépenses (loyer, achat de stock, salaires, etc.) pour le calcul du Bénéfice.
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS depenses_operationnelles (
        id INTEGER PRIMARY KEY,
        date_depense TEXT NOT NULL,
        montant REAL NOT NULL,
        description TEXT,
        categorie TEXT,
        utilisateur_enregistrement TEXT,
        preuve_paiement TEXT,             -- Chemin vers fichier preuve (reçu, facture)
        mode_paiement TEXT,               -- Mode de paiement utilisé
        fournisseur TEXT                  -- Nom du fournisseur
    )
    """)

    # --- 6. TABLE 'consommables' (Gestion de Stock) ---
    # Suivi du niveau de stock des matériaux (ex: papier A4, encre).
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS consommables (
        id INTEGER PRIMARY KEY,
        nom_consommable TEXT NOT NULL UNIQUE,
        unite TEXT,                       -- (Ex: Ramettes, Cartouches, Litres)
        stock_actuel REAL DEFAULT 0.0,
        seuil_alerte REAL DEFAULT 0.0,    -- Déclenche une alerte si stock < seuil
        prix_achat_unitaire REAL DEFAULT 0.0,
        fournisseur TEXT,                 -- Fournisseur principal
        date_dernier_approvisionnement TEXT,
        actif INTEGER DEFAULT 1
    )
    """)

    # --- 7. NOUVELLE TABLE 'mouvements_stock' (Historique des mouvements) ---
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mouvements_stock (
        id INTEGER PRIMARY KEY,
        date_mouvement TEXT NOT NULL,
        consommable_id INTEGER NOT NULL,
        type_mouvement TEXT NOT NULL,     -- 'entree', 'sortie', 'ajustement'
        quantite REAL NOT NULL,
        motif TEXT,                       -- 'vente', 'approvisionnement', 'correction'
        utilisateur TEXT,
        reference_transaction INTEGER,    -- Lien vers transaction si applicable
        notes TEXT,
        FOREIGN KEY (consommable_id) REFERENCES consommables(id)
    )
    """)

    # --- 8. NOUVELLE TABLE 'parametres' (Configuration générale) ---
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS parametres (
        id INTEGER PRIMARY KEY,
        cle TEXT NOT NULL UNIQUE,
        valeur TEXT NOT NULL,
        description TEXT,
        date_modification TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # =====================================================================
    # --- C. INSERTION DES DONNÉES INITIALES ---
    # =====================================================================

    # --- 1. Utilisateurs initiaux ---
    try:
        # Les mots de passe sont hachés avant l'insertion
        utilisateurs_initiaux = [
            ("manager", hacher_mot_de_passe_simple("admin123"), "Manager"),
            ("employe1", hacher_mot_de_passe_simple("vendeur1"), "Employé")
        ]
        
        # Le 'INSERT OR IGNORE' permet de n'insérer que si l'utilisateur n'existe pas déjà
        cursor.executemany("""
        INSERT OR IGNORE INTO utilisateurs (identifiant, mot_de_passe, role) 
        VALUES (?, ?, ?)
        """, utilisateurs_initiaux)
        
        print("2 utilisateurs initiaux (Manager et Employe) ajoutés (ou déjà présents).")

    except Exception as e:
        print(f"Erreur lors de l'insertion des utilisateurs initiaux : {e}")
        
    # --- 2. Services initiaux avec Grilles Tarifaires ---
    try:
        # Définition des grilles tarifaires en JSON pour la logique dégressive
        GRILLE_PHOTOCOPIE = json.dumps([
            {"min": 1, "max": 100, "prix": 50.0},
            {"min": 101, "max": 500, "prix": 40.0},
            {"min": 501, "max": 99999, "prix": 30.0} # Prix dégressif
        ])
        
        GRILLE_IMPRESSION = json.dumps([
            {"min": 1, "max": 10, "prix": 150.0},
            {"min": 11, "max": 99999, "prix": 120.0}
        ])
        
        GRILLE_RELIURE = json.dumps([{"min": 1, "max": 99999, "prix": 1500.0}]) # Prix fixe
        GRILLE_SCAN = json.dumps([{"min": 1, "max": 99999, "prix": 100.0}])

        services_initiaux = [
            ("Photocopie N&B A4", GRILLE_PHOTOCOPIE, "Copie"),
            ("Impression Couleur A4", GRILLE_IMPRESSION, "Impression"),
            ("Reliure 80 pages", GRILLE_RELIURE, "Reliure"),
            ("Scan par page", GRILLE_SCAN, "Numérisation")
        ]
        
        cursor.executemany("""
        INSERT OR IGNORE INTO services (nom_service, grille_tarifaire, categorie) 
        VALUES (?, ?, ?)
        """, services_initiaux)
        
        print("4 services initiaux avec grilles tarifaires ajoutés (ou déjà présents).")

    except sqlite3.IntegrityError:
        pass
        
    # --- 3. Consommables initiaux ---
    try:
        consommables_initiaux = [
            ("Papier A4 (Ramettes)", "Ramettes", 10.0, 3.0, 3000.0, "Fournisseur Principal"),
            ("Cartouche d'Encre N&B", "Unités", 5.0, 1.0, 8000.0, "Fournisseur Principal"),
            ("Cartouche d'Encre Couleur", "Unités", 3.0, 1.0, 12000.0, "Fournisseur Principal")
        ]
        
        cursor.executemany("""
        INSERT OR IGNORE INTO consommables (nom_consommable, unite, stock_actuel, seuil_alerte, prix_achat_unitaire, fournisseur) 
        VALUES (?, ?, ?, ?, ?, ?)
        """, consommables_initiaux)
        
        print("3 consommables initiaux ajoutés (ou déjà présents).")

    except sqlite3.IntegrityError:
        pass

    # --- 4. Paramètres initiaux ---
    try:
        parametres_initiaux = [
            ("nom_entreprise", "Mon Centre de Copie", "Nom de l'entreprise"),
            ("adresse", "123 Rue Principale", "Adresse de l'entreprise"),
            ("telephone", "+225 01 23 45 67 89", "Numéro de téléphone"),
            ("email", "contact@moncentrecopie.ci", "Adresse email"),
            ("devise", "FCFA", "Devise utilisée"),
            ("taux_tva", "0", "Taux de TVA en pourcentage"),
            ("prochain_numero_facture", "1001", "Prochain numéro de facture à utiliser")
        ]
        
        cursor.executemany("""
        INSERT OR IGNORE INTO parametres (cle, valeur, description) 
        VALUES (?, ?, ?)
        """, parametres_initiaux)
        
        print("Paramètres initiaux ajoutés (ou déjà présents).")

    except Exception as e:
        print(f"Erreur lors de l'insertion des paramètres : {e}")

    conn.commit()
    conn.close()
    print(f"Base de données '{DB_NAME}' mise à jour avec succès.")
    print("Nouvelles fonctionnalités :")
    print("- Table mouvements_stock pour l'historique des stocks")
    print("- Table parametres pour la configuration")
    print("- Champs supplémentaires dans les tables existantes")
    print("- Gestion améliorée des clients et factures")

def mise_a_jour_schema():
    """
    Fonction pour mettre à jour le schéma de base de données existant
    sans perdre les données.
    """
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    
    try:
        # Vérifier et ajouter les nouvelles colonnes à la table utilisateurs
        cursor.execute("PRAGMA table_info(utilisateurs)")
        colonnes_utilisateurs = [col[1] for col in cursor.fetchall()]
        
        if 'date_creation' not in colonnes_utilisateurs:
            cursor.execute("ALTER TABLE utilisateurs ADD COLUMN date_creation TEXT DEFAULT CURRENT_TIMESTAMP")
        
        if 'actif' not in colonnes_utilisateurs:
            cursor.execute("ALTER TABLE utilisateurs ADD COLUMN actif INTEGER DEFAULT 1")
        
        # Vérifier et ajouter les nouvelles colonnes à la table services
        cursor.execute("PRAGMA table_info(services)")
        colonnes_services = [col[1] for col in cursor.fetchall()]
        
        if 'categorie' not in colonnes_services:
            cursor.execute("ALTER TABLE services ADD COLUMN categorie TEXT DEFAULT 'Général'")
        
        if 'actif' not in colonnes_services:
            cursor.execute("ALTER TABLE services ADD COLUMN actif INTEGER DEFAULT 1")
        
        if 'date_creation' not in colonnes_services:
            cursor.execute("ALTER TABLE services ADD COLUMN date_creation TEXT DEFAULT CURRENT_TIMESTAMP")
        
        # Continuer avec les autres tables...
        
        print("Mise à jour du schéma terminée avec succès.")
        
    except Exception as e:
        print(f"Erreur lors de la mise à jour du schéma : {e}")
    
    finally:
        conn.commit()
        conn.close()

if __name__ == '__main__':
    setup_database()
    # Décommentez la ligne suivante si vous voulez aussi exécuter la mise à jour
    # mise_a_jour_schema()