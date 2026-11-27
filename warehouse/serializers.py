"""
Serializers convert between JSON and Python/model objects, and validate input.
DRF CharFields trim surrounding whitespace and reject blank values by default;
passwords are the exception (trim_whitespace=False) because spaces are significant.
"""
from rest_framework import serializers

from .models import User


class CurrentUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username", "role"]


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=128, trim_whitespace=False)
