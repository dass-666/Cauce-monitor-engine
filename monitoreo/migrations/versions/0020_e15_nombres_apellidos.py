"""E15 · nombre(s) y apellido(s) por separado en el expediente (opcionales)

- expedientes.nombres, expedientes.apellidos: NULL en los expedientes existentes, que siguen funcionando con «nombre»
  (nombre completo). Cuando se registran, «nombre» es su unión y la huella de duplicado no cambia.
Datos personales: se enmascaran y anonimizan igual que «nombre».

Revision ID: 0020_e15_nombres_apellidos
Revises: 0019_rc3_visto_en
"""
import sqlalchemy as sa
from alembic import op

revision = "0020_e15_nombres_apellidos"
down_revision = "0019_rc3_visto_en"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("expedientes") as b:
        b.add_column(sa.Column("nombres", sa.String(96), nullable=True))
        b.add_column(sa.Column("apellidos", sa.String(96), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("expedientes") as b:
        b.drop_column("apellidos")
        b.drop_column("nombres")
