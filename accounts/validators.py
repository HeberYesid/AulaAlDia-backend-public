import re
from rest_framework import serializers

def validate_password_strength(password: str) -> str:
    """
    Centralized password validation logic.
    Raises serializers.ValidationError if invalid.
    """
    if not password or len(password) < 8:
        raise serializers.ValidationError("La contraseña debe tener al menos 8 caracteres.")
    
    # Aquí puedes añadir más validaciones en el futuro
    # Por ejemplo, requerir números, mayúsculas, etc:
    # if not re.search(r'\d', password):
    #     raise serializers.ValidationError("La contraseña debe contener al menos un número.")
        
    return password
