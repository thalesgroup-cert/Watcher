import json
import logging

from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from django.contrib.auth.models import User
from django.contrib.auth import authenticate
from .core import EFFECT_LEVELS, MAX_PREFERENCES_BYTES, THEME_CHOICES, validate_avatar
from .models import UserProfile

# The access log (logs/access.log): the line of a refused sign-in says who and why, which the answer to the page does not
logger = logging.getLogger('watcher.access')


# Avatar of the profile: the config is checked by core.validate_avatar
class AvatarField(serializers.JSONField):
    def to_internal_value(self, data):
        try:
            return validate_avatar(super().to_internal_value(data))
        except ValueError as exc:
            raise serializers.ValidationError(str(exc))


# User Serializer
class UserSerializer(serializers.ModelSerializer):
    groups = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()

    def get_groups(self, obj):
        return [g.name for g in obj.groups.all()]

    def get_permissions(self, obj):
        return sorted(list(obj.get_all_permissions()))

    class Meta:
        model = User
        fields = ('id', 'username', 'first_name', 'last_name', 'email', 'is_staff', 'is_superuser', 'groups', 'permissions')


# UserProfile Serializer
class UserProfileSerializer(serializers.ModelSerializer):
    theme = serializers.ChoiceField(choices=THEME_CHOICES, allow_blank=True, required=False)
    avatar = AvatarField(required=False, allow_null=True)

    def validate_preferences(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError('The preferences are an object.')
        if len(json.dumps(value)) > MAX_PREFERENCES_BYTES:
            raise serializers.ValidationError('The preferences are too large.')
        if 'effects' in value and value['effects'] not in EFFECT_LEVELS:
            raise serializers.ValidationError({'effects': f'One of: {", ".join(EFFECT_LEVELS)}.'})
        if 'health' in value:
            health = value['health']
            if not isinstance(health, dict) or not isinstance(health.get('email', False), bool):
                raise serializers.ValidationError({'health': 'Expected {"email": true or false}.'})
            # Only the superusers receive the health alerts: nobody else can subscribe
            if not (self.instance and self.instance.user.is_superuser):
                raise serializers.ValidationError({'health': 'Only a superuser can subscribe to the health alerts.'})
        return value

    def update(self, instance, validated_data):
        # Another avatar (or none) replaces the uploaded photo
        if 'avatar' in validated_data:
            instance.avatar_image = None
        return super().update(instance, validated_data)

    class Meta:
        model = UserProfile
        fields = ('theme', 'preferences', 'avatar_color', 'avatar', 'typewriter_enabled', 'ui_zoom_level')


# Login Serializer
class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField()

    def validate(self, data):
        user = authenticate(**data)
        if user and user.is_active:
            return user
        if user and not user.is_active:
            logger.warning('sign-in refused for %r: the account is not active', data.get('username'))
            raise serializers.ValidationError("Account created but not active. Please contact the administrator.")
        # Django refuses an inactive account before this point: the log tells it apart, the answer does not (no way to list accounts)
        inactive = User.objects.filter(username=data.get('username'), is_active=False).exists()
        logger.warning('sign-in refused for %r: %s', data.get('username'),
                       'the account is not active' if inactive else 'incorrect credentials (unknown user or wrong password)')
        raise serializers.ValidationError("Incorrect Credentials")


# Serializer for password change endpoint.
class UserPasswordChangeSerializer(serializers.Serializer):
    old_password = serializers.CharField(required=True, max_length=30)
    password = serializers.CharField(required=True, max_length=30)

    def validate(self, data):
        # add here additional check for password strength if needed
        if not self.context['request'].user.check_password(data.get('old_password')):
            raise serializers.ValidationError({'old_password': 'Wrong password.'})
        validate_password(data.get('password'))
        return data

    def create(self, validated_data):
        self.context['request'].user.set_password(validated_data.get('password'))
        self.context['request'].user.save()
        return self.context['request'].user

    @property
    def data(self):
        # just return success dictionary. you can change this to your need, but i dont think output should be user data after password change
        return {'Success': True}
